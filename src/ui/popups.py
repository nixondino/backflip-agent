"""What floats over other windows: the "agent is active" bar, questions, answers and drawings.

The bar, the answers and the drawings never take the keyboard, and they are left out of the agent's pictures.
"""
from PySide6.QtCore import QEvent, QObject, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ..windows import bring_forward, float_handle
from .components import ACCENT, DANGER, LINE, PANEL, button, label

FLOATS = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
INK = QColor("#ff3b5c")


def _screen():
    return QGuiApplication.primaryScreen().availableGeometry()


class Floating(QFrame):
    def __init__(self, name, look):
        super().__init__(None, FLOATS)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setObjectName(name)
        self.setStyleSheet(f"#{name} {{ {look} }}")

    def appear(self):
        self.show()
        float_handle(int(self.winId()))


class Bar(Floating):
    """Shows what the agent is doing now, with Pause and Stop."""

    def __init__(self, on_pause, on_stop):
        super().__init__("bar", f"background: {PANEL}; border: 1px solid {LINE};")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 8, 10, 8)
        dot = label("●")
        dot.setStyleSheet(f"color: {DANGER};")
        self.words = label()
        self.pause = button("Pause", on_pause)
        for part in (dot, self.words, self.pause, button("Stop", on_stop, "danger")):
            row.addWidget(part)
        self.low = False

    def show_text(self, text, can_pause):
        self.words.setText(text)
        self.pause.setVisible(can_pause)
        self.place()
        self.appear()

    def place(self):
        self.adjustSize()
        room = _screen()
        self.move(room.center().x() - self.width() // 2, room.bottom() - self.height() - 24 if self.low else room.top() + 16)


class Card:
    """A small message at the bottom right of the screen."""

    def __init__(self):
        self.window = None

    def show(self, title, text, buttons=(), seconds=None):
        """buttons is a list of (label, function). Any button also closes the card."""
        self.close()
        self.window = window = Floating("card", f"background: {PANEL}; border: 1px solid {LINE}; border-left: 4px solid {ACCENT};")
        rows = QVBoxLayout(window)
        rows.setContentsMargins(18, 12, 16, 12)
        rows.addWidget(label(title, "muted"))
        words = label(text[:1200], wrap=True)
        words.setFixedWidth(380)
        words.setMinimumHeight(words.heightForWidth(380))
        rows.addWidget(words)
        row = QHBoxLayout()
        row.addStretch(1)
        window.buttons = {}
        for name, function in buttons or [("Close", None)]:
            def press(function=function):
                self.close()
                if function:
                    function()
            window.buttons[name] = button(name, press)
            row.addWidget(window.buttons[name])
        rows.addLayout(row)
        window.words = words
        window.adjustSize()
        room = _screen()
        window.move(room.right() - window.width() - 24, room.bottom() - window.height() - 24)
        window.appear()
        if seconds:
            QTimer.singleShot(int(seconds * 1000), lambda: self.close(window))

    def close(self, only=None):
        if self.window and only in (None, self.window):
            self.window.close()
            self.window.deleteLater()
            self.window = None


class Question(QWidget):
    """Asks for Yes or No, or for something in words. finish(value) is called once."""

    def __init__(self, question, finish, typed=False, quiet=None, secret=False):
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint | Qt.WindowTitleHint | Qt.WindowCloseButtonHint | Qt.CustomizeWindowHint)
        self.setObjectName("question")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setWindowTitle("Backflip has a question" if typed else "Backflip needs your OK")
        self._finish, self._quiet, self.box, self.hint = finish, quiet, None, None
        rows = QVBoxLayout(self)
        rows.setContentsMargins(24, 20, 24, 20)
        rows.setSpacing(14)
        self.words = label(question, wrap=True)
        self.words.setFixedWidth(400)
        self.words.ensurePolished()
        self.words.setMinimumHeight(self.words.heightForWidth(400))
        rows.addWidget(self.words)
        if typed:
            self.box = QLineEdit()
            self.box.setEchoMode(QLineEdit.Password if secret else QLineEdit.Normal)
            self.box.returnPressed.connect(self._answer)
            rows.addWidget(self.box)
            if quiet:
                self.hint = label("I'm listening: just say your answer, or type it.", "muted", wrap=True)
                rows.addWidget(self.hint)
                self._watch = _ByHand(self._by_hand)
                self.box.installEventFilter(self._watch)
        row = QHBoxLayout()
        row.addStretch(1)
        self.no = button("Cancel" if typed else "No", lambda: self.answer(False))
        self.yes = button("Answer" if typed else "Yes, do it", self._answer, "main")
        row.addWidget(self.no)
        row.addWidget(self.yes)
        rows.addLayout(row)
        self.adjustSize()
        room = _screen()
        self.move(room.center().x() - self.width() // 2, room.top() + (room.height() - self.height()) // 3)

    def appear(self):
        self.show()
        self.raise_()
        self.activateWindow()
        bring_forward(int(self.winId()))
        (self.box or self.no).setFocus()  # a stray key press must never mean Yes

    def _answer(self):
        self.answer(self.box.text().strip() if self.box else True)

    def answer(self, value):
        finish, self._finish = self._finish, None
        if finish:
            finish(value)
            self.close()
            self.deleteLater()

    def _by_hand(self):
        if not self._quiet.is_set():
            self._quiet.set()
            self.hint.setText("Press Enter when your answer is ready.")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.answer(False)

    def closeEvent(self, event):
        self.answer(False)


class Preferences(QWidget):
    """What the owner likes. save(values) returns the names of the ones that were refused."""

    def __init__(self, fields, values, apps, save, forget_apps):
        super().__init__(None, Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint | Qt.CustomizeWindowHint)
        self.setObjectName("question")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setWindowTitle("Backflip preferences")
        self.fields, self._save = {}, save
        rows = QVBoxLayout(self)
        rows.setContentsMargins(24, 20, 24, 20)
        rows.setSpacing(6)
        for name, words in fields.items():
            rows.addWidget(label(words))
            box = self.fields[name] = QLineEdit(values.get(name, ""))
            box.setMinimumWidth(420)
            box.returnPressed.connect(self.save)
            rows.addWidget(box)
            rows.addSpacing(6)
        self.apps = label("Apps you use most with Backflip: " + (", ".join(apps) or "none yet"), "muted", wrap=True)
        rows.addWidget(self.apps)
        self.hint = label("Everything here is saved on this PC, and goes to the AI with your commands.", "muted", wrap=True)
        rows.addWidget(self.hint)
        row = QHBoxLayout()
        self.forget = button("Forget my apps", lambda: (forget_apps(), self.apps.setText("I forgot which apps you use.")))
        self.forget.setEnabled(bool(apps))
        row.addWidget(self.forget)
        row.addStretch(1)
        row.addWidget(button("Cancel", self.close))
        row.addWidget(button("Save", self.save, "main"))
        rows.addLayout(row)

    def save(self):
        refused = self._save({name: box.text() for name, box in self.fields.items()})
        if refused:
            self.hint.setText("Not everything was saved: something looks like a password, code or card number.")
            self.fields[refused[0]].setFocus()
        else:
            self.close()


class _ByHand(QObject):
    """Notices that the user clicked in the box or started typing."""

    def __init__(self, tell):
        super().__init__()
        self.tell = tell

    def eventFilter(self, _box, event):
        if event.type() in (QEvent.KeyPress, QEvent.MouseButtonPress):
            self.tell()
        return False


def to_window_units(rect):
    """Real pixels to the units Qt places windows in, which are bigger at higher display scaling."""
    x, y = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    for screen in QGuiApplication.screens():
        area, scale = screen.geometry(), screen.devicePixelRatio()
        if 0 <= x - area.x() < area.width() * scale and 0 <= y - area.y() < area.height() * scale:
            break
    else:
        screen = QGuiApplication.primaryScreen()
        area, scale = screen.geometry(), screen.devicePixelRatio()
    left, right = (area.x() + (value - area.x()) / scale for value in (rect[0], rect[2]))
    top, bottom = (area.y() + (value - area.y()) / scale for value in (rect[1], rect[3]))
    return QRect(round(left), round(top), round(right - left), round(bottom - top))


class Drawing(QWidget):
    """Draws around a place on the screen. Clicks go through the drawing."""

    def __init__(self, rect, shape, text, seconds=7):
        super().__init__(None, FLOATS | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.shape, self.text = shape, text
        place = to_window_units(rect)
        if place.width() < 50:  # a tiny target still gets a drawing you can see
            place.adjust(-20, 0, 20, 0)
        self.box = QRect(4, 4, place.width() + 20, place.height() + 20)
        self.arrow = 90 if shape == "arrow" else 0
        self.setFont(QFont("Segoe UI", 11, QFont.Bold))
        self.label_width = min(420, 24 + self.fontMetrics().horizontalAdvance(text)) if text else 0
        self.setGeometry(place.x() - 14, place.y() - 14, max(place.width() + 28, self.label_width),
                         place.height() + 28 + self.arrow + (44 if text else 0))
        self.show()
        float_handle(int(self.winId()), click_through=True)
        QTimer.singleShot(int(seconds * 1000), self.close)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(INK, 5))
        end = self.box.bottom() + 4 + self.arrow
        if self.shape == "box":
            painter.drawRect(self.box)
        elif self.shape == "arrow":
            middle, tip = self.box.center().x(), self.box.bottom() - 6
            painter.drawLine(middle, end - 4, middle, tip + 20)
            painter.setBrush(INK)
            painter.drawPolygon(QPolygonF([QPointF(middle, tip), QPointF(middle - 11, tip + 24), QPointF(middle + 11, tip + 24)]))
        else:
            painter.drawEllipse(self.box)
        if self.text:
            painter.fillRect(0, end + 4, self.label_width, 38, INK)
            painter.setPen(Qt.white)
            painter.drawText(QRect(12, end + 4, self.label_width - 16, 38), Qt.AlignVCenter, self.text)

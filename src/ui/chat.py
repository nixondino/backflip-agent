"""The conversation in the middle of the window."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from .components import LINE, MUTED, PANEL, TEXT, label

LOOKS = {"you": f"background: #2b4a8f; color: {TEXT};", "phone": f"background: #2b4a8f; color: {TEXT};",
         "backflip": f"background: {PANEL}; border: 1px solid {LINE};", "note": f"color: {MUTED};"}
MOST = 200  # older ones leave the window. They stay in the history


class Conversation(QScrollArea):
    def __init__(self, from_top=False):
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inside = QWidget()
        inside.setObjectName("inside")
        self.rows = QVBoxLayout(inside)
        self.rows.setContentsMargins(24, 16, 24, 16)
        self.rows.setSpacing(10)
        self._after = int(from_top)  # how many things stay below the newest one
        self.rows.addStretch(1)
        self.setWidget(inside)
        self.bubbles = []
        self._at_end = True
        bar = self.verticalScrollBar()
        bar.rangeChanged.connect(lambda _low, high: self._at_end and bar.setValue(high))
        bar.valueChanged.connect(lambda value: setattr(self, "_at_end", value >= bar.maximum() - 40))

    def add(self, text, who="note"):
        row = QHBoxLayout()
        bubble = label(("From your phone\n" if who == "phone" else "") + text, "muted" if who == "note" else "", wrap=True)
        bubble.setStyleSheet(f"QLabel {{ {LOOKS[who]} border-radius: 12px; padding: {'1px' if who == 'note' else '10px 14px'}; }}")
        bubble.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bubble.who, bubble.line = who, row
        if who in ("you", "phone"):
            row.addStretch(1)
        row.addWidget(bubble)
        if who not in ("you", "phone"):
            row.addStretch(1)
        self.rows.insertLayout(self.rows.count() - self._after, row)
        self.bubbles.append(bubble)
        self._fit(bubble)
        if len(self.bubbles) > MOST:
            self._remove(self.bubbles.pop(0))
        if who in ("you", "phone"):  # a new question always scrolls down to it
            self._at_end = True
        QTimer.singleShot(0, lambda: self._at_end and self.verticalScrollBar().setValue(self.verticalScrollBar().maximum()))

    def clear(self):
        while self.bubbles:
            self._remove(self.bubbles.pop())
        self._at_end = True

    def _remove(self, bubble):
        self.rows.removeItem(bubble.line)
        bubble.line.deleteLater()
        bubble.setParent(None)
        bubble.deleteLater()

    def text(self):
        return "\n".join(bubble.text() for bubble in self.bubbles)

    def _fit(self, bubble):
        """As wide as its longest line, up to most of the window. Wrapped labels do not do this by themselves."""
        most = max(200, int((self.viewport().width() - 48) * (1 if bubble.who == "note" else 0.82)))
        bubble.ensurePolished()
        padding = 14 if bubble.who == "note" else 34
        longest = max(bubble.fontMetrics().horizontalAdvance(line) for line in bubble.text().split("\n"))
        width = min(most, longest + padding)
        bubble.setFixedWidth(width)
        bubble.setFixedHeight(bubble.heightForWidth(width))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for bubble in self.bubbles:
            self._fit(bubble)

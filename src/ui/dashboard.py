"""The app window: chats on the left, the conversation in the middle and the current task on the right.

Qt windows may only be used from the main thread. Other threads hand their work over through run_on_ui().
"""
import queue
import sys

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QIcon
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLineEdit, QMainWindow, QMenu, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from ..config import ICON
from ..database.database import PREFERENCES, short
from ..windows import bring_forward
from .chat import Conversation
from .components import ACCENT, GOOD, MUTED, STYLE, WARN, button, label, set_look
from .popups import Bar, Card, Drawing, Preferences, Question
from .questions import COMPLETED, EXECUTING, IDLE, PAUSED, PLANNING, Questions

COLOURS = {IDLE: MUTED, PLANNING: ACCENT, EXECUTING: ACCENT, PAUSED: WARN, COMPLETED: GOOD}
TESTS = (("stop", "Test the stop key"), ("confirm", "Test a question"), ("block", "Test the blocked apps"),
         ("control", "Test mouse and keyboard"), ("groq", "Test the Groq backup"), ("tasks", "Repeat the test tasks"))
ENDINGS = {"completed": "Completed", "stopped": "Stopped", "failed": "It did not work", "working": "Working"}


class Mail(QObject):
    """Wakes the main thread when another thread has put work in the queue."""
    arrived = Signal()


class Window(QMainWindow):
    def __init__(self, on_close):
        super().__init__()
        self.on_close = on_close

    def closeEvent(self, event):
        self.on_close()
        super().closeEvent(event)


class App(Questions):
    def __init__(self, on_command, on_stop, on_test, confirm_timeout, on_live, on_phone, on_pause, history, on_speak=lambda: None):
        self.on_command, self.on_stop, self.on_test, self.on_pause = on_command, on_stop, on_test, on_pause
        self.confirm_timeout, self.history = confirm_timeout, history
        self._queue, self._confirm = queue.Queue(), None
        self.preferences = None
        self._project = None  # where the next new chat goes
        self._task_chat = None  # the chat of the task that runs now
        self._live_steps, self._live_goal, self._live_plan, self._active = [], "", [], None

        self.qt = QApplication.instance() or QApplication(sys.argv[:1])
        self.qt.setStyleSheet(STYLE)
        self.qt.setWindowIcon(QIcon(str(ICON)))
        self.qt.setQuitOnLastWindowClosed(False)  # a closing question must not end the app
        self.mail = Mail()
        self.mail.arrived.connect(self._drain, Qt.QueuedConnection)

        self.root = Window(self._closing)
        self.root.setWindowTitle("Backflip")
        middle = QWidget()
        row = QHBoxLayout(middle)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._build_side(on_phone))
        row.addWidget(self._build_middle(on_live, on_speak), 1)
        row.addWidget(self._build_task())
        self.root.setCentralWidget(middle)
        room = QGuiApplication.primaryScreen().availableGeometry()
        self.root.setMinimumSize(min(880, room.width()), min(520, room.height()))
        self.root.resize(min(1200, int(room.width() * 0.92)), min(760, int(room.height() * 0.88)))
        self.root.move(room.center() - self.root.rect().center())

        self.card, self.bar, self.drawings = Card(), Bar(self._pause, on_stop), []
        self._refresh_chats()
        self.set_status(IDLE)
        self._show_task("", [])
        self.root.show()
        self.entry.setFocus()

    # ---- building the window ----
    def _build_side(self, on_phone):
        side = QFrame()
        side.setObjectName("side")
        side.setFixedWidth(232)
        rows = QVBoxLayout(side)
        rows.setContentsMargins(14, 16, 14, 14)
        rows.setSpacing(8)
        rows.addWidget(label("Backflip", "title"))
        rows.addSpacing(4)
        rows.addWidget(button("+  New chat", self._new_chat, "main"))
        rows.addWidget(button("+  New project", self._new_project))
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(12)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._chat_menu)
        self.tree.itemClicked.connect(self._picked)
        self.tree.setToolTip("Right-click a chat or a project to rename, move or delete it")
        rows.addWidget(self.tree, 1)
        self.phone = button("Phone", on_phone, tip="Control Backflip from your phone")
        rows.addWidget(self.phone)
        rows.addWidget(button("Preferences", self._show_preferences))
        tests = button("Tests")
        menu = QMenu(tests)
        for name, words in TESTS:
            menu.addAction(words, lambda name=name: self.on_test(name))
        tests.setMenu(menu)
        self.tests = menu
        rows.addWidget(tests)
        return side

    def _build_middle(self, on_live, on_speak):
        middle = QWidget()
        middle.setObjectName("middle")
        middle.setAttribute(Qt.WA_StyledBackground)
        rows = QVBoxLayout(middle)
        rows.setContentsMargins(0, 0, 0, 16)
        rows.setSpacing(8)
        top = QHBoxLayout()
        top.setContentsMargins(24, 16, 24, 0)
        self.heading = label("New chat", "heading")
        self.status = label()
        top.addWidget(self.heading, 1)
        top.addWidget(self.status)
        rows.addLayout(top)
        self.output = Conversation()
        rows.addWidget(self.output, 1)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(24, 0, 24, 0)
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("Tell Backflip what to do")
        self.entry.returnPressed.connect(self._submit)
        self.listen = button("🎤  Listen", on_live, tip="A conversation: it listens, answers, and listens again. Or hold Ctrl+Alt+Space")
        self.speaks = button("🔊  Voice: on", on_speak, tip="Says the answers aloud")
        bottom.addWidget(self.entry, 1)
        bottom.addWidget(self.speaks)
        bottom.addWidget(self.listen)
        bottom.addWidget(button("Run", self._submit, "main"))
        rows.addLayout(bottom)
        return middle

    def _build_task(self):
        side = QFrame()
        side.setObjectName("task")
        side.setFixedWidth(264)
        rows = QVBoxLayout(side)
        rows.setContentsMargins(16, 18, 16, 14)
        rows.setSpacing(8)
        self.task_title = label("Current task", "heading")
        self.goal = label(wrap=True)
        self.plan = label(name="plan", wrap=True)
        self.steps = Conversation(from_top=True)
        self.steps.rows.setContentsMargins(0, 4, 8, 4)
        self.steps.rows.setSpacing(7)
        rows.addWidget(self.task_title)
        rows.addWidget(self.goal)
        rows.addWidget(self.plan)
        rows.addWidget(self.steps, 1)
        row = QHBoxLayout()
        self.pause = button("Pause", self._pause, tip="Waits before the next step")
        self.stop = button("Stop", self.on_stop, "danger", "Stops at once. Ctrl+Alt+Q does the same")
        row.addWidget(self.pause, 1)
        row.addWidget(self.stop, 1)
        rows.addLayout(row)
        self.note = label(name="muted", wrap=True)
        rows.addWidget(self.note)
        return side

    # ---- safe from any thread ----
    def run_on_ui(self, func, *args):
        self._queue.put((func, args))
        self.mail.arrived.emit()

    def say(self, text, who="note", chat=None):
        """who is "you", "phone", "backflip" or "note". It is only shown while its chat is open."""
        self.run_on_ui(self._say, text, who, chat)

    def open_chat(self, first_words):
        if not self._chat:
            self._chat = self.history.new_chat(first_words, self._project)
            self.run_on_ui(self._chat_was_made, self._chat)
        return self._chat

    def begin_task(self, goal, chat):
        self.run_on_ui(self._begin_task, goal, chat)

    def step(self, text):
        self.run_on_ui(self._step, text)

    def show_plan(self, tasks):
        self.run_on_ui(self._show_plan, tasks)

    def set_status(self, state):
        self.state = state
        self.run_on_ui(self._set_status, state)

    def set_active(self, text):
        """Shows the bar with this text, or hides it when text is None."""
        self.run_on_ui(self._set_active, text)

    def set_pausing(self, on):
        """on means that the task waits before its next step."""
        self.run_on_ui(self._set_pausing, on)

    def set_live(self, on):
        """Shows on the button whether listening is on."""
        self.run_on_ui(self._set_live, on)

    def set_speaking(self, on):
        """Shows on the button whether answers are said aloud."""
        self.run_on_ui(self.speaks.setText, "🔊  Voice: on" if on else "🔇  Voice: off")

    def set_phone(self, on):
        """Shows on the button whether the phone is connected."""
        self.run_on_ui(self.phone.setText, "Phone: on" if on else "Phone")

    def set_note(self, text):
        """How many free requests are left."""
        self.run_on_ui(self.note.setText, text.replace("  ·  ", "\n").replace(":  ", ":\n").replace("  (", "\n("))

    def move_banner(self):
        """Moves the bar to the other end of the screen, when it covers something the agent has to click."""
        self.run_on_ui(self._move_bar)

    def cancel_confirm(self):
        self.run_on_ui(self._cancel_confirm)

    def minimise(self):
        """Gets out of the way, so that the user's own window is the active one."""
        self.run_on_ui(self.root.showMinimized)

    def bring_back(self):
        self.run_on_ui(self._bring_back)

    def show_reply(self, text, title="Backflip"):
        """Shows an answer on the screen, for long enough to read it."""
        self.run_on_ui(self.card.show, title[:60], text, (), max(8, len(text) / 12))

    def draw(self, rect, shape, text):
        self.run_on_ui(self._draw, rect, shape, text)

    # ---- main thread only ----
    def _drain(self):
        while True:
            try:
                func, args = self._queue.get_nowait()
            except queue.Empty:
                return
            func(*args)

    def _submit(self):
        text = self.entry.text().strip()
        if text:
            self.entry.clear()
            self.on_command(text)

    def _say(self, text, who, chat):
        if chat in (None, self._chat):
            self.output.add(text, who)
        if who != "note":
            self._refresh_chats()

    def _set_status(self, state):
        self.status.setText(f"●  {state}")
        self.status.setStyleSheet(f"color: {COLOURS[state]};")
        self._set_buttons()

    def _set_buttons(self):
        working = self._active is not None
        self.stop.setEnabled(working)
        self.pause.setEnabled(working and self.state in (PLANNING, EXECUTING, PAUSED) and not self._confirm)

    def _set_active(self, text):
        self._active = text
        self._set_buttons()
        if text is None:
            self.bar.hide()
            self.bar.low = False
        else:
            self.bar.show_text(text, self.pause.isEnabled())

    def _move_bar(self):
        self.bar.low = not self.bar.low
        if self.bar.isVisible():
            self.bar.place()

    def _pause(self):
        self.on_pause()

    def _set_pausing(self, on):
        for made in (self.pause, self.bar.pause):
            made.setText("Resume" if on else "Pause")
            set_look(made, "main" if on else "")
        if on:
            self._before_pause = self.state
            self.set_status(PAUSED)
            self._set_active("Paused  ·  it waits before the next step")
        elif self.state == PAUSED:
            self.set_status(self._before_pause)
            self._set_active("Going on  ·  Ctrl+Alt+Q stops")

    def _set_live(self, on):
        self.listen.setText("🎤  Stop listening" if on else "🎤  Listen")
        set_look(self.listen, "danger" if on else "")

    # ---- the current task ----
    def _begin_task(self, goal, chat):
        self._task_chat, self._live_goal, self._live_steps, self._live_plan = chat, goal, [], []
        if chat == self._chat:
            self._show_task(goal, [], "Current task")

    def _step(self, text):
        self._live_steps.append(text)
        if self._task_chat == self._chat:
            self._add_step(text, len(self._live_steps))

    def _show_plan(self, tasks):
        self._live_plan = tasks
        if self._task_chat == self._chat:
            self._draw_plan(tasks)

    def _draw_plan(self, tasks):
        marks = {"done": "✓", "failed": "✗", "working": "▶", "waiting": "○"}
        self.plan.setText("\n".join(f"{marks[state]}  {short(text, 70)}  ({agent})" for agent, text, state in tasks))
        self.plan.setVisible(len(tasks) > 1)

    def _show_preferences(self):
        self.preferences = Preferences({name: words for name, (words, _) in PREFERENCES.items()}, self.history.preferences(),
                                       [row["name"] for row in self.history.top_apps()], self.history.save_preferences,
                                       self.history.forget_apps)
        self.preferences.show()
        self.preferences.activateWindow()

    def _add_step(self, text, number):
        self.steps.add(f"{number}.  {text}", "note")

    def _show_task(self, goal, steps, title="Current task"):
        self.task_title.setText(title)
        self.goal.setText(goal if len(goal) < 200 else goal[:200] + "…")
        self.goal.setVisible(bool(goal))
        self._draw_plan(())
        self.steps.clear()
        for number, text in enumerate(steps, 1):
            self._add_step(text, number)
        if not goal:
            self.steps.add("The steps appear here while Backflip works.", "note")

    # ---- chats and projects ----
    def _refresh_chats(self):
        chats, projects = self.history.chats(), self.history.projects()
        closed = {self.tree.topLevelItem(i).data(0, Qt.UserRole) for i in range(self.tree.topLevelItemCount())
                  if not self.tree.topLevelItem(i).isExpanded()}
        self.tree.clear()
        for number, name in [*((row["id"], row["name"]) for row in projects), (None, "Chats")]:
            mark = ("project", number)
            group = QTreeWidgetItem([name])
            group.setData(0, Qt.UserRole, mark)
            group.setForeground(0, QColor(MUTED))
            self.tree.addTopLevelItem(group)
            for chat in chats:
                if chat["project_id"] == number:
                    item = QTreeWidgetItem([chat["title"]])
                    item.setData(0, Qt.UserRole, ("chat", chat["id"]))
                    group.addChild(item)
                    if chat["id"] == self._chat:
                        self.tree.setCurrentItem(item)
                        self.heading.setText(chat["title"])
            group.setExpanded(mark not in closed)

    def _chat_was_made(self, chat):
        self._refresh_chats()

    def _new_chat(self, project=None):
        self._chat, self._project = None, project
        self.output.clear()
        self.tree.setCurrentItem(None)
        self.heading.setText("New chat")
        self._show_task("", [])
        self.entry.setFocus()

    def _picked(self, item):
        kind, number = item.data(0, Qt.UserRole)
        if kind == "chat":
            self._show_chat(number)

    def _show_chat(self, chat):
        self._chat = chat
        self.output.clear()
        for message in self.history.messages(chat):
            self.output.add(message["text"], message["who"])
        if chat == self._task_chat:
            self._show_task(self._live_goal, self._live_steps)
            self._draw_plan(self._live_plan)
        else:
            task, steps = self.history.last_task(chat)
            self._show_task(task["goal"] if task else "", steps, f"Last task: {ENDINGS[task['state']]}" if task else "Current task")
        self._refresh_chats()

    def _chat_menu(self, where):
        item = self.tree.itemAt(where)
        if item:
            self.menu_for(*item.data(0, Qt.UserRole)).popup(self.tree.viewport().mapToGlobal(where))

    def menu_for(self, kind, number):
        menu = self._menu = QMenu(self.tree)
        if kind == "project":
            menu.addAction("New chat here", lambda: self._new_chat(number))
            if number is not None:
                menu.addAction("Rename", lambda: self._ask_name("What should the project be called?", self.history.rename_project, number))
                menu.addAction("Delete project, keep its chats", lambda: self._change(self.history.delete_project, number))
            return menu
        menu.addAction("Rename", lambda: self._ask_name("What should the chat be called?", self.history.rename_chat, number))
        places = menu.addMenu("Move to")
        for project in [*self.history.projects(), {"id": None, "name": "Chats"}]:
            place = QAction(project["name"], places)
            place.triggered.connect(lambda _checked=False, to=project["id"]: self._change(self.history.move_chat, number, to))
            places.addAction(place)
        menu.addAction("Delete", lambda: self._delete_chat(number))
        return menu

    def _change(self, func, *args):
        func(*args)
        self._refresh_chats()

    def _ask_here(self, question, then, typed):
        """A question from the window itself. A question from a task goes first."""
        if self._confirm:
            self._say("Please answer the open question first.", "note", None)
        else:
            self._show_confirm(question, lambda value: value and then(value), typed)

    def _ask_name(self, question, func, *first):
        self._ask_here(question, lambda name: self._change(func, *first, name), True)

    def _new_project(self):
        self._ask_name("What should the project be called?", self.history.new_project)

    def _delete_chat(self, chat):
        def delete(_yes):
            self.history.delete_chat(chat)
            if chat == self._chat:
                self._new_chat()
            self._refresh_chats()

        self._ask_here("Delete this chat, with its messages and steps? This cannot be undone.", delete, False)

    # ---- questions and what floats on the screen ----
    def _show_confirm(self, question, finish, typed=False, quiet=None, secret=False):
        self._cancel_confirm()

        def close(value):
            self._confirm = None
            finish(value)
            self._set_buttons()

        self._confirm = Question(question, close, typed, quiet, secret)
        self._confirm.appear()
        self._set_buttons()

    def _offer(self, quiet, text, seconds):
        """Shows what was heard as the answer, unless the user is typing or has answered."""
        if quiet.is_set() or not self._confirm:
            return
        self._confirm.box.setText(text)
        self._confirm.hint.setText("OK. Say it again, or type it." if not text else
                                   f"I'll use this in {seconds} seconds. Say it again to change it, or click it to edit." if seconds
                                   else "Is this right? Say \"yes\", say it again, or click it to edit.")

    def _cancel_confirm(self):
        if self._confirm:
            self._confirm.answer(False)

    def _edit(self, text):
        self._bring_back()
        self.entry.setText(text)
        self.entry.setFocus()

    def _bring_back(self):
        self.root.setWindowState(self.root.windowState() & ~Qt.WindowMinimized)
        self.root.show()
        self.root.raise_()
        self.root.activateWindow()
        bring_forward(int(self.root.winId()))

    def _draw(self, rect, shape, text):
        self.drawings = [old for old in self.drawings if old.isVisible()] + [Drawing(rect, shape, text)]

    def _closing(self):
        self.on_stop()
        self._cancel_confirm()
        self.card.close()
        if self.preferences:
            self.preferences.close()
        self.bar.hide()
        self.qt.quit()

    def close(self):
        self.root.close()

    def close_after(self, seconds):
        QTimer.singleShot(int(seconds * 1000), self.close)

    def run(self):
        self.qt.exec()

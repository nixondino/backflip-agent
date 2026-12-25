"""Uses the real mouse and keyboard on a small test window, with Windows' answers faked."""
import os
import threading
import time
import tkinter as tk

import pytest

pyautogui = pytest.importorskip("pyautogui", exc_type=Exception)
from src import screen
from src.actions import BadAction, Hands, Observation, Refused, to_pixels, validate
from src.config import load_config
from src.controls import Control
from src.safety import Blocklist, Stopped, StopSwitch
from src.windows import WindowInfo

RECT = (100, 100, 500, 400)


class FakeSystem:
    def __init__(self):
        self.window = WindowInfo("Test", "test.exe", 1, 99, RECT)
        self.owner = 99

    def active_window(self):
        return self.window

    def pid_at(self, x, y):
        return self.owner

    windows = []

    def open_windows(self):
        return self.windows

    def focus(self, window):
        self.window = window
        return True


class FakeEyes:
    controls, password = [], False

    def read_controls(self, window):
        return self.controls

    def typing_into_password(self):
        return self.password

    box, names = None, ["Asha K", "Video call"]

    def names_at_top(self, window):
        return self.names

    def focused_box(self):
        return self.box() if callable(self.box) else self.box


@pytest.fixture
def desk():
    root = tk.Tk()
    root.geometry("400x300+100+100")
    text = tk.Text(root)
    text.pack(fill="both", expand=True)
    root.update()
    pyautogui.moveTo(300, 250)  # with no window manager, keys go to the window under the mouse
    root.focus_force()
    text.focus_set()
    root.update()
    clicks = []
    for number in (1, 3):
        text.bind(f"<Button-{number}>", lambda e, n=number: clicks.append((n, e.x_root, e.y_root)), add="+")
    text.bind("<Double-Button-1>", lambda e: clicks.append(("double", e.x_root, e.y_root)), add="+")

    system, eyes, asked = FakeSystem(), FakeEyes(), []
    hands = Hands(StopSwitch(), Blocklist(load_config()), lambda q: asked.append(q) or False,
                  {"Notepad": "notepad.exe"}, system, eyes)
    hands.root, hands.text, hands.clicks, hands.asked = root, text, clicks, asked
    hands.seen = Observation(system.window, [Control(1, "Button", "File", (150, 150, 190, 170)),
                                             Control(2, "Button", "Send", (300, 300, 340, 320))])
    eyes.controls = hands.seen.controls
    yield hands
    root.destroy()


def update(root, seconds=0.2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.01)


@pytest.mark.parametrize("action", [
    None, {}, {"action": "run_command", "command": "dir"}, {"action": "click"},
    {"action": "click", "control_id": 7}, {"action": "click", "x": 1200, "y": 5},
    {"action": "click", "x": True, "y": 5}, {"action": "type_text"}, {"action": "press_keys", "keys": "ctrl+bogus"},
    {"action": "scroll", "direction": "in", "amount": 1}, {"action": "open_app", "name": "cmd"},
    {"action": "wait", "seconds": 60},
])
def test_bad_actions_are_rejected(action):
    with pytest.raises(BadAction):
        validate(action, Observation(WindowInfo("", "")), {"notepad": "notepad.exe"})


def test_positions():
    assert to_pixels(0, 0, (-1920, 10, 0, 1090)) == (-1920, 10)
    assert to_pixels(1000, 1000, (-1920, 10, 0, 1090)) == (-1, 1089)


def test_click_by_name_and_by_position(desk):
    desk.perform({"action": "click", "control_id": 1}, desk.seen)
    update(desk.root)
    assert desk.clicks == [(1, 170, 160)]
    desk.clicks.clear()
    desk.perform({"action": "right_click", "x": 500, "y": 500}, desk.seen)
    update(desk.root)
    assert desk.clicks == [(3, *to_pixels(500, 500, RECT))]
    desk.clicks.clear()
    desk.perform({"action": "double_click", "control_id": 1}, desk.seen)
    update(desk.root)
    assert ("double", 170, 160) in desk.clicks


def test_key_names_are_not_typed(desk):
    with pytest.raises(BadAction, match="press_keys"):
        desk.perform({"action": "type_text", "text": "Agent Test{ENTER}"}, desk.seen)
    desk.perform({"action": "type_text", "text": "if (x) {tab} else"}, desk.seen)


def test_own_popup_moves_out_of_the_way(desk):
    desk.system.owner, moved = os.getpid(), []

    def move():
        moved.append(1)
        desk.system.owner = 99

    desk.move_banner = move
    desk.perform({"action": "click", "control_id": 1}, desk.seen)
    update(desk.root)
    assert moved and desk.clicks


def test_type_and_keys(desk):
    desk.perform({"action": "type_text", "text": "Hello, World! 42"}, desk.seen)
    update(desk.root)
    assert desk.text.get("1.0", "end-1c") == "Hello, World! 42"
    desk.perform({"action": "press_keys", "keys": "backspace"}, desk.seen)
    update(desk.root)
    assert desk.text.get("1.0", "end-1c") == "Hello, World! 4"


def test_typed_line_breaks(desk):
    desk.perform({"action": "type_text", "text": "Milk\nEggs\nBread"}, desk.seen)
    update(desk.root)
    assert desk.text.get("1.0", "end-1c") == "Milk\nEggs\nBread"


def test_typing_tamil(desk, monkeypatch):
    """Tk on Linux cannot receive Tamil keys, so this checks what is sent instead."""
    sent = []
    monkeypatch.setattr(desk._keyboard, "type", sent.append)
    desk.perform({"action": "type_text", "text": "பால், முட்டை"}, desk.seen)
    assert "".join(sent) == "பால், முட்டை"


def test_draw(desk):
    drawn = []
    desk.draw = lambda *args: drawn.append(args)
    desk.perform({"action": "draw", "control_id": 1, "shape": "arrow", "text": "Here"}, desk.seen)
    desk.perform({"action": "draw", "x": 500, "y": 500}, desk.seen)
    x, y = to_pixels(500, 500, RECT)
    assert drawn == [((150, 150, 190, 170), "arrow", "Here"), ((x - 40, y - 25, x + 40, y + 25), "circle", "")]
    with pytest.raises(BadAction):
        desk.perform({"action": "draw", "control_id": 1, "shape": "spiral"}, desk.seen)


def test_scroll(desk):
    desk.text.insert("1.0", "line\n" * 200)
    desk.root.update()
    desk.perform({"action": "scroll", "direction": "down", "amount": 3}, desk.seen)
    update(desk.root)
    assert desk.text.yview()[0] > 0


@pytest.mark.parametrize("action", [{"action": "click", "control_id": 2},
                                    {"action": "click", "x": 550, "y": 700}])
def test_send_button_asks_even_when_clicked_by_position(desk, action):
    with pytest.raises(Refused):
        desk.perform(action, desk.seen)
    assert '"Send"' in desk.asked[0]
    update(desk.root)
    assert not desk.clicks


@pytest.mark.parametrize("change", ["password", "blocked", "moved", "covered", "run box", "terminal"])
def test_refusals(desk, change):
    action = {"action": "type_text", "text": "secret"}
    if change == "password":
        desk.eyes.password = True
    elif change == "blocked":
        desk.system.window = WindowInfo("My Bank", "chrome.exe", 1, 99, RECT)
    elif change == "moved":
        desk.system.window = WindowInfo("Test", "test.exe", 1, 99, (0, 0, 400, 300))
    elif change == "covered":
        desk.system.owner, action = 5, {"action": "click", "control_id": 1}
    elif change == "run box":
        action = {"action": "press_keys", "keys": "winleft+r"}
    elif change == "terminal":
        desk.system.window = WindowInfo("C:\\", "WindowsTerminal.exe", 1, 99, RECT)
    with pytest.raises(Refused):
        desk.perform(action, desk.seen)
    update(desk.root)
    assert desk.text.get("1.0", "end-1c") == "" and not desk.clicks


def info(title, process, hwnd):
    return WindowInfo(title, process, hwnd, hwnd, RECT)


@pytest.mark.parametrize("name,before,after,expected", [
    ("notepad", [], [info("Untitled - Notepad", "Notepad.exe", 7)], 7),  # opened behind
    ("notepad", [info("a - Notepad", "Notepad.exe", 7)], [], 7),  # a tab in a window that was open
    ("notepad", [], [info("Chat", "other.exe", 8), info("Untitled - Notepad", "Notepad.exe", 7)], 7),
    ("browser", [info("News - Mozilla Firefox", "firefox.exe", 9)], [], 9),
    ("calculator", [], [info("Calculator", "ApplicationFrameHost.exe", 5)], 5),
])
def test_opened_app_is_brought_to_the_front(desk, monkeypatch, name, before, after, expected):
    desk.apps = {"notepad": "notepad.exe", "browser": "https://www.google.com", "calculator": "calc.exe"}
    desk.system.windows = before
    monkeypatch.setattr(desk, "open_app", lambda name: setattr(desk.system, "windows", after + before))
    desk.perform({"action": "open_app", "name": name}, None)
    assert desk.system.window.hwnd == expected


def test_app_that_never_appears(desk, monkeypatch):
    desk.system.windows = [info("Other", "other.exe", 3)]
    monkeypatch.setattr(desk, "open_app", lambda name: None)
    monkeypatch.setattr(desk.switch, "sleep", lambda seconds: None)
    with pytest.raises(Refused, match="did not come to the front"):
        desk.perform({"action": "open_app", "name": "Notepad"}, None)
    assert desk.system.window.hwnd == 1


CHROME = [info("Notepad tips - Google Chrome", "chrome.exe", 21), info("News - Google Chrome", "chrome.exe", 22)]


@pytest.mark.parametrize("name,ids", [("google chrome", [21, 22]), ("chrome", [21, 22]), ("browser", [21, 22]),
                                      ("notepad", [23]), ("calculator", [24]), ("whatsapp", [25])])
def test_close_app(desk, monkeypatch, name, ids):
    monkeypatch.setattr(desk.switch, "sleep", lambda seconds: None)
    desk.system.windows = [*CHROME, info("list - Notepad", "Notepad.exe", 23),
                           info("Calculator", "ApplicationFrameHost.exe", 24), info("WhatsApp", "WhatsApp.Root.exe", 25)]
    closed = []

    def close(window):
        closed.append(window.hwnd)
        desk.system.windows = [w for w in desk.system.windows if w.hwnd != window.hwnd]

    monkeypatch.setattr(desk.system, "close", close, raising=False)
    with pytest.raises(Refused, match="You said no"):
        desk.perform({"action": "close_app", "name": name}, None)
    assert not closed and "I want to close" in desk.asked[0]
    desk.ask = lambda question: True
    assert "it is closed" in desk.perform({"action": "close_app", "name": name}, None)
    assert closed == ids
    with pytest.raises(Refused, match="No window of"):
        desk.perform({"action": "close_app", "name": name}, None)


def test_app_that_stays_open_is_not_called_closed(desk, monkeypatch):
    monkeypatch.setattr(desk.switch, "sleep", lambda seconds: None)
    monkeypatch.setattr(desk.system, "close", lambda window: None, raising=False)
    desk.ask = lambda question: True
    desk.system.windows = [info("list - Notepad", "Notepad.exe", 23), info("My bank", "bank.exe", 26)]
    with pytest.raises(Refused, match="still open"):
        desk.perform({"action": "close_app", "name": "Notepad"}, None)
    with pytest.raises(Refused, match="off limits"):
        desk.perform({"action": "close_app", "name": "bank"}, None)


CHAT = WindowInfo("WhatsApp", "WhatsApp.Root.exe", 1, 99, RECT)


def in_window(desk, window, *controls):
    desk.system.window = desk.seen.window = window
    desk.eyes.controls = desk.seen.controls = list(controls)
    desk.goal = "Send hello to Asha"


def test_chat_message_is_shown_before_it_is_sent(desk):
    in_window(desk, CHAT)
    desk.perform({"action": "click", "x": 134, "y": 500}, desk.seen)  # the chat list
    desk.perform({"action": "type_text", "text": "Hi\nthere"}, desk.seen)
    update(desk.root)
    assert desk.text.get("1.0", "end-1c") == "Hi\nthere" and not desk.asked
    with pytest.raises(Refused):
        desk.perform({"action": "press_keys", "keys": "enter", "reason": "Send it to Asha"}, desk.seen)
    assert "Hi\nthere" in desk.asked[0] and "Send it to Asha" in desk.asked[0]
    with pytest.raises(Refused):  # now even the left side has to be approved
        desk.perform({"action": "click", "x": 134, "y": 500}, desk.seen)
    desk.ask = lambda question: True
    desk.perform({"action": "press_keys", "keys": "enter"}, desk.seen)
    assert desk.draft == ""


def test_approved_typing_is_not_sending(desk):
    in_window(desk, CHAT)
    desk.ask = lambda question: desk.asked.append(question) or True
    desk.perform({"action": "type_text", "text": "hello", "risk": "high"}, desk.seen)
    update(desk.root)
    assert desk.draft == "hello" and "only types it" in desk.asked[0]
    desk.eyes.box = lambda: ("Type a message", desk.text.get("1.0", "end-1c"))
    desk.text.bind("<Return>", lambda e: "break")  # the app ignores Enter
    with pytest.raises(Refused, match="was not sent"):
        desk.perform({"action": "press_keys", "keys": "enter"}, desk.seen)
    assert desk.draft == "hello" and 'Message: "hello"' in desk.asked[1]
    desk.eyes.box = iter([("Type a message", "hello"), ("Type a message", "")]).__next__
    assert "left the box" in desk.perform({"action": "press_keys", "keys": "enter"}, desk.seen)
    assert desk.draft == "" and len(desk.asked) == 3


def test_searching_for_a_chat_is_not_a_message(desk):
    in_window(desk, CHAT)
    desk.eyes.box = ("Search or start a new chat", "Asha")
    with pytest.raises(Refused, match="search box"):  # the model gets one reminder
        desk.perform({"action": "type_text", "text": "Asha"}, desk.seen)
    desk.perform({"action": "type_text", "text": "Asha"}, desk.seen)
    assert desk.draft == ""


def test_clearing_asks_first(desk):
    row, clear = Control(1, "ListItem", "Asha", (150, 150, 350, 190)), Control(2, "Button", "Clear", (240, 160, 260, 180))
    in_window(desk, CHAT, row, clear)
    for number in (1, 2):  # the clear button sits on top of the row
        desk.asked.clear()
        with pytest.raises(Refused):
            desk.perform({"action": "click", "control_id": number, "target": "Clear Asha"}, desk.seen)
        assert '"Clear"' in desk.asked[0]
    in_window(desk, WindowInfo("Calculator", "ApplicationFrameHost.exe", 1, 99, RECT), clear)
    desk.asked.clear()
    desk.perform({"action": "click", "control_id": 2}, desk.seen)
    assert not desk.asked


def test_chat_list_moved_while_thinking(desk):
    row = Control(1, "ListItem", "Asha", (150, 150, 350, 190))
    in_window(desk, CHAT, row)
    desk.eyes.controls = [Control(1, "ListItem", "Ravi", row.rect)]
    with pytest.raises(Refused, match="Something else"):
        desk.perform({"action": "click", "control_id": 1, "target": "Asha chat"}, desk.seen)
    desk.eyes.controls.append(Control(2, "ListItem", "Asha", (150, 200, 350, 240)))
    desk.perform({"action": "click", "control_id": 1, "target": "Asha chat"}, desk.seen)
    update(desk.root)
    assert desk.clicks == [(1, 250, 220)]


def test_a_call_is_never_clicked_by_mistake(desk):
    call = Control(1, "Button", "Voice call", (300, 110, 340, 130))
    in_window(desk, CHAT, call, Control(2, "Button", "End call", (150, 200, 190, 220)))
    with pytest.raises(Refused, match="Voice call"):  # the wrong number for a person
        desk.perform({"action": "click", "control_id": 1, "target": "Asha"}, desk.seen)
    with pytest.raises(Refused, match="Voice call"):
        desk.perform({"action": "click", "control_id": 1, "reason": "Click on Asha chat to open it"}, desk.seen)
    assert not desk.asked
    for action in ({"action": "click", "control_id": 1, "target": "Voice call"}, {"action": "click", "x": 550, "y": 60}):
        desk.asked.clear()
        with pytest.raises(Refused):
            desk.perform(action, desk.seen)
        assert '"Voice call"' in desk.asked[0]
    desk.asked.clear()
    desk.perform({"action": "click", "control_id": 2, "target": "End call"}, desk.seen)
    update(desk.root)
    assert not desk.asked and len(desk.clicks) == 1


def test_own_chat_can_be_clicked(desk):
    in_window(desk, CHAT, Control(1, "DataItem", "+00 123 (You) Monday Pinned chat", (150, 150, 350, 190)))
    desk.perform({"action": "click", "control_id": 1, "reason": "Click on your own chat to open it."}, desk.seen)
    update(desk.root)
    assert len(desk.clicks) == 1


def test_wrong_chat_is_noticed(desk, tmp_path):
    in_window(desk, CHAT)
    desk.eyes.names = ["Ravi", "Video call"]
    typing = {"action": "type_text", "text": "hello"}
    with pytest.raises(Refused, match="looks like 'Ravi'"):
        desk.perform(typing, desk.seen)
    assert not desk.asked
    with pytest.raises(Refused, match="You said no"):
        desk.perform(typing, desk.seen)
    assert 'the open chat is "Ravi"' in desk.asked[0]
    desk.eyes.names = []
    with pytest.raises(Refused):
        desk.perform({"action": "press_keys", "keys": "enter"}, desk.seen)
    assert "can't read which chat" in desk.asked[1]
    file = tmp_path / "a.pdf"
    file.write_text("x")
    with pytest.raises(Refused, match="You said no"):
        desk.attach(file, desk.seen)
    update(desk.root)
    assert desk.text.get("1.0", "end-1c") == ""


def test_moving_the_mouse_to_answer_is_not_a_stop(desk):
    in_window(desk, CHAT, Control(1, "Button", "Send", (300, 300, 340, 320)))

    def answer(question):
        def drift():
            for i in range(25):
                pyautogui.moveTo(150 + i * 8, 380)
                time.sleep(0.03)
        threading.Thread(target=drift, daemon=True).start()
        desk.asked.append(question)
        return True

    desk.ask = answer
    desk.perform({"action": "click", "control_id": 1, "target": "Send button"}, desk.seen)
    update(desk.root)
    assert desk.clicks == [(1, 320, 310)] and not desk.switch.is_stopped and "Open chat: Asha K" in desk.asked[0]


def test_line_breaks_in_a_chat_use_shift(desk):
    in_window(desk, CHAT)
    pressed = []
    desk.text.bind("<Shift-Return>", lambda e: pressed.append("shift+enter") or "break")
    desk.text.bind("<Return>", lambda e: pressed.append("enter") or "break")
    desk.perform({"action": "type_text", "text": "a\nb"}, desk.seen)
    update(desk.root)
    assert pressed == ["shift+enter"]


def test_unknown_button_in_a_chat_asks(desk):
    in_window(desk, CHAT)
    with pytest.raises(Refused):
        desk.perform({"action": "click", "x": 900, "y": 950}, desk.seen)
    assert desk.asked


def test_attach_only_in_chats(desk, monkeypatch, tmp_path):
    copied, file = [], tmp_path / "report.pdf"
    file.write_text("x")
    monkeypatch.setattr("src.files.copy_file", copied.append)
    with pytest.raises(Refused, match="only attach files in a chat"):
        desk.attach(file, desk.seen)
    in_window(desk, CHAT)
    with pytest.raises(Refused, match="not there"):
        desk.attach(tmp_path / "gone.pdf", desk.seen)
    desk.attach(file, desk.seen)
    assert copied == [file]
    with pytest.raises(Refused):
        desk.perform({"action": "press_keys", "keys": "enter"}, desk.seen)
    assert str(file) in desk.asked[0]


def test_windows_settings_ask_before_a_change(desk):
    window = WindowInfo("Settings", "ApplicationFrameHost.exe", 1, 99, RECT)
    in_window(desk, window, Control(1, "ListItem", "System", (150, 150, 190, 170)),
              Control(2, "Button", "Night light", (300, 300, 340, 320)))
    desk.perform({"action": "click", "control_id": 1}, desk.seen)
    assert not desk.asked
    for action in ({"action": "click", "control_id": 2}, {"action": "click", "x": 550, "y": 700},
                   {"action": "click", "x": 900, "y": 100}):
        desk.asked.clear()
        with pytest.raises(Refused):
            desk.perform(action, desk.seen)
        assert desk.asked


def test_typing_stops_when_the_window_changes(desk):
    original, calls = desk.system.window, []

    def active_window():
        calls.append(1)
        return original if len(calls) < 5 else WindowInfo("Other", "other.exe", 2, 50, RECT)

    desk.system.active_window = active_window
    with pytest.raises(Refused):
        desk.perform({"action": "type_text", "text": "x" * 100}, desk.seen)
    update(desk.root)
    assert 0 < len(desk.text.get("1.0", "end-1c")) < 40


def test_stop_ends_typing(desk):
    desk.root.after(100, desk.switch.stop)
    import threading
    result = []

    def work():
        try:
            desk.perform({"action": "type_text", "text": "x" * 2000}, desk.seen)
        except Stopped:
            result.append("stopped")

    thread = threading.Thread(target=work)
    thread.start()
    update(desk.root, 0.6)
    thread.join(1)
    assert result == ["stopped"]


def test_picture_is_the_window_and_small(desk):
    desk.text.configure(bg="#ff0000")
    update(desk.root)
    picture = screen.capture(RECT, 200)
    assert max(picture.size) == 200
    assert picture.getpixel((100, 100)) == (255, 0, 0)
    screen.wait_until_still(RECT, desk.switch)


def test_a_window_with_nothing_to_see_does_not_end_the_task(desk, monkeypatch):
    monkeypatch.setattr(desk.switch, "sleep", lambda seconds: None)
    hidden, seen_at = WindowInfo("Test", "test.exe", 1, 99, (0, 0, 0, 0)), []

    def active():
        seen_at.append(1)
        return hidden if len(seen_at) < 4 else WindowInfo("Test", "test.exe", 1, 99, RECT)

    monkeypatch.setattr(desk.system, "active_window", active)
    assert desk.observe(with_picture=False).window.rect == RECT  # it came back after Alt+Tab
    monkeypatch.setattr(desk.system, "active_window", lambda: hidden)
    with pytest.raises(Refused, match="nothing to see"):
        desk.observe()


def test_a_big_app_that_is_open_is_not_started_again(desk, monkeypatch):
    game, base = (WindowInfo(f"{title} - Roblox Studio", "RobloxStudioBeta.exe", n, 9, RECT)
                  for n, title in enumerate(("Game", "Baseplate"), 5))
    started, front = [], []
    monkeypatch.setattr(desk.switch, "sleep", lambda seconds: None)
    monkeypatch.setattr(desk, "apps", {"roblox studio": "C:/Roblox Studio.lnk"})
    monkeypatch.setattr(desk, "one_window", ["roblox studio"])
    monkeypatch.setattr(desk, "open_in_front", lambda *a: started.append(1))
    monkeypatch.setattr(desk.system, "open_windows", lambda: [game, base], raising=False)
    monkeypatch.setattr(desk.system, "focus", lambda w: front.append(w) or True, raising=False)
    monkeypatch.setattr(desk.system, "active_window", lambda: base)
    monkeypatch.setattr(desk, "goal", "insert a new Part in Roblox Studio")
    desk._open_in_front("roblox studio")
    assert not started and not front  # the place in front stays in front
    monkeypatch.setattr(desk.system, "active_window", lambda: None)
    desk._open_in_front("roblox studio")
    assert not started and front == [game]  # the last one that was used
    monkeypatch.setattr(desk, "goal", "open a new Roblox Studio")
    desk._open_in_front("roblox studio")
    assert started

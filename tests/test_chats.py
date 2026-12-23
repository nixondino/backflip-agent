"""The fixed way to open a chat, tried on a pretend chat app. No screen is used."""
import pytest

pytest.importorskip("pyautogui", exc_type=Exception)
from src import chats
from src.actions import BadAction, CannotDo, Hands, Observation, Refused
from src.config import load_config
from src.controls import Control
from src.safety import Blocklist, StopSwitch, match_chat
from src.windows import WindowInfo

WINDOW = WindowInfo("WhatsApp", "WhatsApp.Root.exe", 1, 99, (0, 0, 1000, 800))
SEARCH, INSIDE, BOX = (40, 90, 240, 120), (700, 90, 950, 120), (300, 740, 900, 780)


class FakeApp:
    """Knows its chats, what is open, and where the cursor is. It is also the eyes and the system."""

    def __init__(self, *people, opened="Ravi", hint=""):
        self.people, self.opened, self.hint = people, opened, hint
        self.focus_on, self.typed, self.sent, self.clicks = "message", {"search": "", "message": ""}, [], []
        self.search_works = self.header = True
        self.file, self.pasted, self.shows_file = "", False, True
        self.loading = 0  # how many looks until the app has loaded
        self.filter, self.old_message = "All", ""

    # what Windows would say
    def rows(self):
        found = [p for p in self.people if self.typed["search"].lower() in p.lower() + p.replace(" ", "") and self.filter in ("All", p)]
        return [(p, (40, 140 + 60 * i, 240, 190 + 60 * i)) for i, p in enumerate(found)]

    def named_items(self, window, area):
        if self.loading:
            self.loading -= 1
            return []
        items = [("Edit", "Search", INSIDE), ("Edit", "Type a message", BOX), ("Button", "Voice call", (900, 30, 940, 60))]
        if self.search_works:
            items.append(("Edit", "Search or start a new chat", SEARCH))
        if self.old_message and self.typed["search"]:
            items += [("Text", "Messages", (60, 400, 200, 420)), ("DataItem", self.old_message, (40, 430, 240, 480))]
        items += [("Button", "All", (50, 122, 80, 138)), ("Button", "Favourites", (90, 122, 150, 138))]
        for name, (left, top, right, bottom) in self.rows():
            items += [("DataItem", f"{name} Yesterday Okay", (left, top, right, bottom)),
                      ("Text", name, (left + 40, top + 5, right - 60, top + 25))]
        if self.pasted and self.shows_file:
            items.append(("Text", self.file, (500, 100, 600, 120)))
        x1, y1, x2, y2 = area[0] * 1000, area[1] * 800, area[2] * 1000, area[3] * 800
        return [Control(i, kind, name, r) for i, (kind, name, r) in enumerate(items, 1)
                if x1 <= (r[0] + r[2]) / 2 <= x2 and y1 <= (r[1] + r[3]) / 2 <= y2]

    def names_at_top(self, window):
        return [f"Contact info {self.opened}", "Video call"] if self.header else ["Video call"]

    def read_controls(self, window):
        return []

    def focused_box(self):
        name, rect = {"search": ("Search or start a new chat", SEARCH), "message": ("Type a message", BOX)}[self.focus_on]
        return name, self.typed[self.focus_on] or (self.hint if self.focus_on == "message" else ""), rect

    def typing_into_password(self):
        return False

    window = WINDOW

    def active_window(self):
        return self.window

    def focus(self, window):
        return True

    # what the hands do
    def click(self, kind, point, window, approved=False):
        self.clicks.append(point)
        for place, rect in (("search", SEARCH), ("message", BOX)):
            if rect[0] <= point[0] <= rect[2] and rect[1] <= point[1] <= rect[3]:
                self.focus_on = place
        if point == (65, 130):
            self.filter = "All"
        for name, rect in self.rows():
            if rect[0] <= point[0] <= rect[2] and rect[1] <= point[1] <= rect[3]:
                self.opened, self.focus_on = name, "message"
                self.typed["search"] = ""
                return

    def letters(self, text, seen, in_chat):
        self.typed[self.focus_on] += text

    def press(self, *keys):
        if keys == ("backspace",):
            self.typed[self.focus_on] = ""
        elif keys == ("ctrl", "v"):
            self.pasted = True
        elif keys == ("enter",) and self.pasted:
            self.sent.append((self.opened, self.file))
            self.pasted = False
        elif keys == ("enter",) and self.focus_on == "message":
            self.sent.append((self.opened, self.typed["message"]))
            self.typed["message"] = ""


@pytest.fixture
def use(monkeypatch):
    def start(app, goal, answer=True):
        switch, asked = StopSwitch(), []
        monkeypatch.setattr(switch, "sleep", lambda seconds: None)
        hands = Hands(switch, Blocklist(load_config()), lambda q: asked.append(q) or answer,
                      {"WhatsApp": "whatsapp:"}, app, app)
        monkeypatch.setattr(hands, "_click", app.click)
        monkeypatch.setattr(hands, "_type_letters", app.letters)
        for module in (chats.pyautogui,):
            monkeypatch.setattr(module, "hotkey", app.press)
            monkeypatch.setattr(module, "press", app.press)
        hands.goal, hands.asked = goal, asked
        hands.do = lambda **action: hands.perform(action, Observation(WINDOW))
        return hands
    return start


def test_sends_to_the_right_person(use):
    app = FakeApp("Ravi", "Asha K", "Meena")
    hands = use(app, "send hello to Asha")
    assert "left the box" in hands.do(action="send_message", name="Asha", text="hello")
    assert app.sent == [("Asha K", "hello")] and hands.draft == ""
    assert len(hands.asked) == 1 and "Open chat: Asha K" in hands.asked[0] and '"hello"' in hands.asked[0]


@pytest.mark.parametrize("window", [None, WindowInfo("list - Notepad", "notepad.exe", 7, 70, (0, 0, 9, 9))])
def test_opens_the_chat_app_itself(use, monkeypatch, window):
    app, opened = FakeApp("Asha"), []
    app.window = window
    hands = use(app, "send hello to Asha")

    def open_in_front(name):
        opened.append(name)
        app.window = WINDOW

    monkeypatch.setattr(hands, "_open_in_front", open_in_front)
    monkeypatch.setattr("src.actions.screen.wait_until_still", lambda rect, switch: None)
    hands.perform({"action": "send_message", "name": "Asha", "text": "hello"}, None)
    assert opened == ["whatsapp"] and app.sent == [("Asha", "hello")]
    hands.goal, app.window = "send hello to Asha on Telegram", WINDOW
    with pytest.raises(CannotDo, match="can't find Telegram"):
        hands.do(action="send_message", name="Asha", text="hello")


@pytest.mark.parametrize("answer,shows", [(True, True), (False, True), (True, False)])
def test_sends_a_file(use, monkeypatch, tmp_path, answer, shows):
    path = tmp_path / "plan.md"
    path.write_text("x")
    app = FakeApp("Ravi", "Asha K")
    hands = use(app, "send plan.md to Asha", answer=answer)
    app.shows_file = shows
    monkeypatch.setattr("src.files.copy_file", lambda p: setattr(app, "file", p.name))
    if answer and shows:
        assert "pressed Enter" in hands.send_file(path, "Asha")
        assert app.sent == [("Asha K", "plan.md")]
    else:
        with pytest.raises(Refused):
            hands.send_file(path, "Asha")
        assert app.sent == [] and app.pasted == answer
    assert len(hands.asked) == 1 and "Open chat: Asha K" in hands.asked[0] and str(path) in hands.asked[0]


def test_saying_no_sends_nothing(use):
    app = FakeApp("Asha")
    with pytest.raises(Refused, match="You said no"):
        use(app, "send hello to Asha", answer=False).do(action="send_message", name="Asha", text="hello")
    assert app.sent == []


@pytest.mark.parametrize("opened", ["Ravi", "+00 12345 67890 (You)"])
@pytest.mark.parametrize("name,goal", [("my own chat", "send hello to my own chat"),
                                       ("1234567890", "send hello to 1234567890")])
def test_own_chat(use, opened, name, goal):
    app = FakeApp("+00 12345 67890 (You)", "Ravi", opened=opened)
    hands = use(app, goal)
    hands.do(action="send_message", name=name, text="hello")
    assert app.sent == [("+00 12345 67890 (You)", "hello")] and "CHECK FIRST" not in hands.asked[0]


def test_own_chat_behind_a_filter_and_an_old_search(use):
    app = FakeApp("Ravi", "+00 12345 67890 (You)")
    app.filter, app.typed["search"] = "Ravi", "old search"
    use(app, "send hello to my own chat").do(action="send_message", name="my own chat", text="hello")
    assert app.sent == [("+00 12345 67890 (You)", "hello")]


def test_no_own_chat_is_said_plainly(use):
    app = FakeApp("Ravi")
    with pytest.raises(CannotDo, match="couldn't find your own chat.*Nothing was sent"):
        use(app, "send hello to my own chat").do(action="send_message", name="my own chat", text="hello")
    assert app.opened == "Ravi" and app.typed["message"] == ""


def test_old_message_is_not_a_person(use):
    app = FakeApp("Ravi")
    app.old_message = "Asha is coming"
    with pytest.raises(CannotDo):
        use(app, "send hello to Asha").do(action="open_chat", name="Asha")
    assert app.opened == "Ravi"


@pytest.mark.parametrize("answer", [True, False])
def test_only_sending_can_be_approved_aloud(use, answer):
    app, aloud = FakeApp("Asha"), []
    app.typed["message"] = "old words"
    hands = use(app, "send hello to Asha")
    hands.ask_aloud = lambda question: aloud.append(question) or answer
    if answer:
        hands.do(action="send_message", name="Asha", text="hello")
    else:
        with pytest.raises(Refused, match="You said no"):
            hands.do(action="send_message", name="Asha", text="hello")
    assert len(aloud) == 1 and '"hello"' in aloud[0] and app.sent == [("Asha", "hello")] * answer
    assert len(hands.asked) == 1 and "old words" in hands.asked[0]  # replacing text still needs a click


def test_two_people_with_the_name(use):
    app = FakeApp("Asha Home", "Asha Work")
    hands = use(app, "send hello to Asha")
    with pytest.raises(Refused, match="More than one chat fits: Asha Home.*Asha Work"):
        hands.do(action="open_chat", name="Asha")
    assert app.opened == "Ravi"
    assert "'Asha Work' is open" in hands.do(action="open_chat", name="Asha Work")


def test_nobody_with_that_name(use):
    app = FakeApp("Ravi", "Meena")
    with pytest.raises(Refused, match='find a chat called "Asha"'):
        use(app, "send hello to Asha").do(action="send_message", name="Asha", text="hello")
    assert app.typed["message"] == "" and app.opened == "Ravi"


def test_search_box_inside_a_chat_is_never_used(use):
    app = FakeApp("Asha")
    app.search_works = False
    with pytest.raises(Refused, match="can't find the search box"):
        use(app, "send hello to Asha").do(action="open_chat", name="Asha")
    assert app.clicks == []


def test_waits_for_an_app_that_is_still_loading(use):
    app = FakeApp("Asha")
    app.loading = 20
    use(app, "send hello to Asha").do(action="send_message", name="Asha", text="hello")
    assert app.sent == [("Asha", "hello")]


def test_text_left_in_the_box(use):
    app = FakeApp("Asha")
    app.typed["message"] = "old words"
    hands = use(app, "send hello to Asha")
    hands.do(action="send_message", name="Asha", text="hello")
    assert "old words" in hands.asked[0] and app.sent == [("Asha", "hello")]
    app = FakeApp("Asha", hint="Type a message")
    hands = use(app, "send hello to Asha")
    hands.do(action="send_message", name="Asha", text="hello")
    assert len(hands.asked) == 1


def test_name_at_the_top_cannot_be_read(use):
    app = FakeApp("Asha")
    app.header = False
    hands = use(app, "send hello to Asha")
    hands.do(action="send_message", name="Asha", text="hello")
    assert all("can't read which chat" in question for question in hands.asked)


def test_typing_in_a_search_box_is_pointed_out(use):
    app = FakeApp("Asha")
    app.focus_on = "search"
    with pytest.raises(Refused, match="search box"):
        use(app, "send hello to Asha").do(action="type_text", text="hello")


@pytest.mark.parametrize("who,name,score", [
    ("Asha", "asha", 3), ("Asha", "Asha K", 2), ("Asha", "Hi from Asha", 1), ("Asha", "Ravi", 0),
    ("Laxshmi", "Lakshmi", 2), ("me", "+00 123 (You)", 3), ("me", "Ravi", 0),
    ("12345 67890", "+00 1234567890", 3), ("12345678901", "+00 1234567890", 0),
])
def test_match(who, name, score):
    assert match_chat(who, name) == score


def test_nothing_is_sent_twice(use, monkeypatch, tmp_path):
    app = FakeApp("Asha", "Ravi")
    hands = use(app, "send hello to Asha and Ravi")
    again = {"action": "send_message", "name": "Asha", "text": "hello"}
    hands.guide(again, None)
    hands.perform(again, None)
    with pytest.raises(Refused, match="already sent"):
        hands.guide(again, None)
    with pytest.raises(Refused, match="already sent"):
        hands.guide({"action": "type_text", "text": "hello"}, Observation(WINDOW))
    hands.guide({**again, "name": "Ravi"}, None)
    hands.goal = "send hello to Asha twice"
    hands.guide(again, None)

    path = tmp_path / "plan.md"
    path.write_text("x")
    hands.goal = "send plan.md to Asha"
    monkeypatch.setattr("src.files.copy_file", lambda p: setattr(app, "file", p.name))
    hands.send_file(path, "Asha")
    with pytest.raises(Refused, match="already sent"):
        hands.send_file(path, "Asha")
    assert len(app.sent) == 2


def test_working_in_a_chat_by_hand_is_redirected_once(use):
    hands = use(FakeApp("Asha"), "write hello to Asha but do not send it")
    typing = {"action": "type_text", "text": "hello"}
    with pytest.raises(Refused, match="use send_message"):
        hands.guide(typing, Observation(WINDOW))
    hands.guide(typing, Observation(WINDOW))
    seen = Observation(WINDOW, [Control(1, "Button", "Attach", (0, 0, 9, 9))])
    with pytest.raises(Refused, match="send_file"):
        hands.guide({"action": "click", "control_id": 1}, seen)
    hands.guide({"action": "click", "control_id": 1}, seen)


def test_the_app_is_not_a_person(use):
    with pytest.raises(BadAction, match="not the app"):
        use(FakeApp("Asha"), "send hello to my own chat").do(action="send_message", name="WhatsApp", text="hello")


def test_a_button_named_in_the_reason_is_the_right_one(use):
    hands, opening = use(FakeApp("Asha"), "send plan.md"), Control(9, "Button", "Open", (0, 0, 9, 9))
    hands._meant({"reason": "The file is already selected, so I will click Open to attach it."}, opening)
    hands._meant({"reason": "The file is selected, so I will click the 'Open' button to attach it."}, opening)
    with pytest.raises(Refused):
        hands._meant({"reason": "Click on Asha in the list"}, Control(3, "Button", "Voice call", (0, 0, 9, 9)))

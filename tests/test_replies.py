"""Answering for the owner, tried on the pretend chat app from test_chats.py. No screen is used."""
import pytest

from tests.test_chats import WINDOW, FakeApp, use  # noqa: F401
from src import replies
from src.controls import Control
from src.replies import Replies, newest, only_ours_is_new
from src.safety import Stopped
from src.windows import WindowInfo

THEM = {"last_from": "them", "message": "Are you coming?", "reply": "Yes, at six", "question": ""}
ME = {"last_from": "me", "message": "", "reply": "", "question": ""}


class Chat(FakeApp):
    """Also shows a conversation. arrives[n] is what the other person has written by the nth look."""

    def __init__(self, *people, arrives=(), **more):
        super().__init__(*people, **more)
        self.talk, self.arrives, self.looks = ["Hi"], dict(arrives), 0

    def named_items(self, window, area):
        found = super().named_items(window, area)
        if area == replies.chats.MESSAGES:
            self.looks += 1
            if self.looks in self.arrives:
                self.arrives[self.looks](self) if callable(self.arrives[self.looks]) else self.talk.append(self.arrives[self.looks])
            for i, text in enumerate(self.talk[-8:]):
                found += [Control(0, "Text", text, (400, 200 + 40 * i, 600, 220 + 40 * i)),
                          Control(0, "Text", "10:31 PM", (610, 200 + 40 * i, 650, 220 + 40 * i))]
        return found

    def press(self, *keys):
        before = len(self.sent)
        super().press(*keys)
        self.talk += [text for _, text in self.sent[before:]]


@pytest.fixture
def start(use, monkeypatch):  # noqa: F811
    monkeypatch.setattr(replies.screen, "capture", lambda rect: "picture")

    def begin(app, drafts, answers, goal="Reply to Asha for me, she asks about the party", facts=(), minutes=0.5):
        hands = use(app, goal)
        run = Replies(hands, goal, None, None, None, lambda text: run.shown.append(text), minutes)
        run.shown, run.prompts, run.asked, drafts, answers, facts = [], [], [], list(drafts), list(answers), list(facts)
        run.draft = lambda system, text, picture, schema: run.prompts.append(text) or (drafts.pop(0) if drafts else ME)
        run.approve = lambda question: run.asked.append(question) or answers.pop(0)
        run.ask_text = lambda question: run.asked.append(question) or facts.pop(0)
        return run
    return begin


def test_answers_each_new_message_after_a_yes(start):
    app = Chat("Ravi", "Asha K", arrives={12: "Bring cake"})
    run = start(app, [THEM, {**THEM, "message": "Bring cake", "reply": "Sure"}], [True, True])
    end = run.run("Asha")
    assert app.sent == [("Asha K", "Yes, at six"), ("Asha K", "Sure")]
    assert "Are you coming?" in run.asked[0] and "Yes, at six" in run.asked[0] and "party" in run.prompts[0]
    assert len(run.prompts) == 2  # our own replies and the quiet time cost no requests
    assert "2 messages" in end and "nothing new" in end


@pytest.mark.parametrize("answer", [False, "stop"])
def test_no_means_nothing_is_sent_or_typed(start, answer):
    app = Chat("Asha")
    end = start(app, [THEM], [answer]).run("Asha")
    assert app.sent == [] and app.typed["message"] == ""
    assert ("you said stop" in end) == (answer == "stop")


def test_the_draft_can_be_changed_by_voice(start):
    app = Chat("Asha")
    run = start(app, [THEM, {**THEM, "reply": "Yes, at seven"}], ["say that I come at seven", True])
    run.run("Asha")
    assert "say that I come at seven" in run.prompts[1] and app.sent == [("Asha", "Yes, at seven")]


def test_asks_the_owner_for_what_it_does_not_know(start):
    app = Chat("Asha")
    run = start(app, [{**THEM, "reply": "", "question": "When will you arrive?"}, THEM], [True], facts=["at six"])
    run.run("Asha")
    assert "When will you arrive?" in run.asked[0] and "at six" in run.prompts[1] and len(app.sent) == 1


def test_nothing_to_answer(start):
    for answer in (ME, {**THEM, "last_from": "unclear"}, {**THEM, "reply": ""}, {}):
        app = Chat("Asha")
        run = start(app, [answer], [])
        run.run("Asha")
        assert run.asked == [] and app.sent == []


def test_pauses_while_something_else_is_in_front(start):
    other = WindowInfo("list - Notepad", "notepad.exe", 7, 70, (0, 0, 9, 9))
    app = Chat("Asha")
    run = start(app, [ME], [])
    real, count = run._look, []

    def look():
        count.append(1)
        app.window = other if 5 < len(count) < 9 else WINDOW
        app.opened = "Ravi" if 10 < len(count) < 14 else "Asha"
        return real()

    run._look = look
    run.run("Asha")
    assert sum("Paused" in text for text in run.shown) == 2 and len(run.prompts) == 1


def test_not_sent_when_the_chat_changed_during_the_question(start):
    app = Chat("Asha", "Ravi")
    run = start(app, [THEM], [])
    run.approve = lambda question: setattr(app, "opened", "Ravi") or True
    run.run("Asha")
    assert app.sent == [] and any("Not sent" in text for text in run.shown)


def test_not_sent_when_the_box_holds_something_else(start, monkeypatch):
    app = Chat("Asha")
    run = start(app, [THEM], [True])
    monkeypatch.setattr(run.hands, "_type_letters", lambda text, seen, in_chat: app.letters("wrong" if app.focus_on == "message" else text, seen, in_chat))
    run.run("Asha")
    assert app.sent == [] and app.typed["message"] == "" and run.sent == 0


def test_a_message_that_came_during_the_question_is_answered_next(start):
    app = Chat("Asha")
    run = start(app, [THEM, {**THEM, "reply": "Sure"}], [])
    said = []
    run.approve = lambda question: said.append(1) or (len(said) > 1 or app.talk.append("Bring cake") or True)
    run.run("Asha")
    assert [text for _, text in app.sent] == ["Yes, at six", "Sure"]


def test_own_chat_and_unreadable_apps_are_refused(start):
    app = Chat("+00 12345 67890 (You)", opened="+00 12345 67890 (You)")
    run = start(app, [], [], goal="reply for me in my own chat")
    with pytest.raises(run.hands.CannotDo, match="own chat"):
        run.run("my own chat")
    app = Chat("Asha")
    app.talk = []
    run = start(app, [], [])
    with pytest.raises(run.hands.CannotDo, match="can't read the messages"):
        run.run("Asha")


def test_stop_key_ends_it(start):
    app = Chat("Asha", arrives={4: lambda app: run.hands.switch.stop()})
    run = start(app, [ME], [])
    run.hands.switch.sleep = lambda seconds: run.hands.switch.check()
    with pytest.raises(Stopped):
        run.run("Asha")


def test_what_counts_as_a_message(use):  # noqa: F811
    app = Chat("Asha")
    app.talk = ["Delivered", "Read", "Today", "12/3/2026", "ok", "2 unread messages", "ok", "\u0b9a\u0bb0\u0bbf"]
    assert newest(use(app, "x"), WINDOW) == ["ok", "ok", "\u0b9a\u0bb0\u0bbf"]
    assert only_ours_is_new(["a", "b"], ["b", "See you  soon"], "See you soon")
    assert not only_ours_is_new(["a", "b"], ["b", "See you", "c"], "See you soon")

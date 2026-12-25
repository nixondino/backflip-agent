"""The loop and the Gemini connection, with the AI and the hands faked."""
import http.server
import json
import threading
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PIL import Image

pytest.importorskip("pyautogui", exc_type=Exception)
from src.actions import CannotDo, Declined, Observation, Refused
from src.agents.computer_agent import CHECK, SCHEMA, Agent, message_missing
from src.config import load_config
from src.controls import Control
from src.providers import ProviderError, base, gemini, groq, make_provider
from src.screen import looks_same
from src.safety import Stopped, StopSwitch
from src.usage import Usage, _pacific
from src.windows import WindowInfo

DONE = {"reason": "Finished", "action": "done", "summary": "All done", "risk": "low"}
CLICK = {"reason": "Open it", "action": "click", "control_id": 1, "risk": "low"}
SEEN = Observation(WindowInfo("Note", "notepad.exe", 1), [Control(1, "MenuItem", "File", (0, 0, 9, 9))],
                   Image.new("RGB", (20, 10)))


class FakeHands:
    apps = {"notepad": "notepad.exe"}

    draft, attached = "", ()

    def __init__(self, error=None, seen=SEEN, static=False):
        self.static, self.looks = static, 0
        self.focused, self.system = [], self
        self.switch, self.done, self.error, self.seen = StopSwitch(), [], error, seen

    def observe(self):
        if self.seen is None:
            raise Refused("off limits")
        if self.static:
            return self.seen
        self.looks += 1  # every look shows something new
        return replace(self.seen, window=replace(self.seen.window, title=f"Note {self.looks}"))

    def open_apps(self):
        return ["notepad"]

    def focus(self, window):
        self.focused.append(window.title)

    def guide(self, action, seen):
        pass

    def perform(self, action, seen):
        if self.error:
            raise self.error
        self.done.append(action["action"])
        self.last = action


class FakeAI:
    def __init__(self, *answers, verdicts=()):
        self.verdicts, self.checks, self.schemas = list(verdicts), [], []
        self.answers, self.prompts, self.images, self.optional = list(answers), [], [], []

    def decide(self, system, text, image, schema, switch, picture_optional=False, hard=False):
        if schema is CHECK:
            self.checks.append(text)
            verdict = self.verdicts.pop(0) if self.verdicts else True
            if isinstance(verdict, Exception):
                raise verdict
            return {"done": verdict, "why": "It is still open."}
        self.schemas.append(schema)
        self.prompts.append(text)
        self.optional.append(picture_optional)
        self.images.append(image)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def run(ai, hands=None, answer="blue", max_steps=25):
    hands = hands or FakeHands()
    return Agent(hands, ai, lambda q: answer, lambda s: None, max_steps).run("test goal"), hands


def test_works_until_done():
    ai = FakeAI(CLICK, DONE)
    reply, hands = run(ai)
    assert reply == "All done" and hands.done == ["click"]
    assert "test goal" in ai.prompts[0] and "1. MenuItem 'File'" in ai.prompts[0]
    assert "click on MenuItem 'File'" in ai.prompts[1]


def test_blocked_window_is_never_sent():
    ai = FakeAI({"reason": "x", "action": "open_app", "name": "notepad", "risk": "low"}, DONE)
    reply, hands = run(ai, FakeHands(seen=None))
    assert reply == "All done" and ai.images == [None, None]
    assert "No window can be used" in ai.prompts[0]


def test_bad_answer_gets_one_more_try():
    ai = FakeAI({"action": "run_command"}, DONE)
    assert run(ai)[0] == "All done"
    assert "not usable" in ai.prompts[1]
    reply, hands = run(FakeAI(ValueError("not JSON")))
    assert "an answer I can't use" in reply and not hands.done


def test_endings():
    assert "25 steps" in run(FakeAI(CLICK))[0]
    assert "You said no" in run(FakeAI(CLICK), FakeHands(Declined("no")))[0]
    assert "stuck" in run(FakeAI(CLICK), FakeHands(Refused("covered")))[0]
    question = {"reason": "?", "action": "ask_user", "question": "Which colour?", "risk": "low"}
    ai = FakeAI(question, DONE)
    assert run(ai)[0] == "All done" and "The owner answered: blue" in ai.prompts[1]
    assert "needed an answer" in run(FakeAI(question), answer=None)[0]


def test_steps_that_change_nothing():
    ai = FakeAI(CLICK, CLICK, DONE)
    assert run(ai, FakeHands(static=True))[0] == "All done"
    assert "Nothing visible changed" in ai.prompts[1] and "clearly different way" in ai.prompts[2]
    ai = FakeAI(CLICK)
    reply, hands = run(ai, FakeHands(static=True))
    assert hands.done == ["click", "click"]  # the third identical try is refused
    assert "tried twice" in ai.prompts[-1] and "kept coming back" in reply
    keys = [{"reason": "x", "action": "press_keys", "keys": k, "risk": "low"} for k in "abcdefg"]
    reply, hands = run(FakeAI(*keys), FakeHands(static=True))
    assert "stuck" in reply and len(hands.done) == 5


def test_opening_twice_then_asking_is_not_a_dead_end():
    """From a real run: after the owner answered, opening the app again was refused."""
    opening = {"reason": "x", "action": "open_app", "name": "notepad", "risk": "low"}
    question = {"reason": "?", "action": "ask_user", "question": "What now?", "risk": "low"}
    reply, hands = run(FakeAI(opening, opening, question, opening, DONE), FakeHands(static=True))
    assert reply == "All done" and hands.done == ["open_app"] * 3
    assert hands.focused == ["Note"]


def test_result_is_checked_before_it_says_done():
    ai = FakeAI(DONE, CLICK, DONE, verdicts=[False, True])
    reply, hands = run(ai)
    assert reply == "All done" and hands.done == ["click"] and len(ai.checks) == 2
    assert "it did nothing" in ai.checks[0] and "still open" in ai.prompts[1]
    assert run(FakeAI(DONE, verdicts=[False, False]))[0] == "I don't think that worked. It is still open."
    assert "couldn't double-check" in run(FakeAI(DONE, verdicts=[ProviderError("no")]))[0]


def test_missing_words_are_insisted_on():
    incomplete = {"reason": "x", "action": "send_message", "name": "Asha", "risk": "low"}
    ai = FakeAI(incomplete, {**incomplete, "text": "hello"}, DONE)
    assert run(ai)[1].done == ["send_message"]
    assert "text" not in ai.schemas[0]["required"]
    assert {"name", "text"} <= set(ai.schemas[1]["required"])
    assert ai.schemas[1]["properties"]["action"]["enum"] == ["send_message"] and "text" not in ai.schemas[2]["required"]


def test_the_real_problem_is_told():
    assert run(FakeAI(CLICK), FakeHands(CannotDo("I couldn't find it.")))[0] == "I couldn't find it."
    bad = {"reason": "x", "action": "send_message", "name": "Asha", "risk": "low"}
    reply, _ = run(FakeAI(CLICK, bad, bad), FakeHands(Refused("The box is missing")))
    assert reply == "I got stuck, so I stopped. The box is missing."


def test_failed_step_is_shown_to_the_checker():
    ai = FakeAI(CLICK, DONE, verdicts=[False, False])
    assert "don't think that worked" in run(ai, FakeHands(Refused("No window")))[0]
    assert "NOT DONE: No window" in ai.checks[0] and "notepad" in ai.checks[0]


def test_never_says_sent_while_the_message_is_in_the_box():
    hands = FakeHands()
    hands.draft = "hello"
    reply, _ = run(FakeAI(DONE), hands)
    assert reply == "It is in the chat box, but I have not sent it."

    hands = FakeHands()
    hands.draft = "hello"

    def perform(action, seen):
        hands.draft = ""
        return "The message left the box."

    hands.perform = perform
    ai = FakeAI(DONE, step("press_keys", keys="enter"), DONE)
    assert run(ai, hands)[0] == "All done"
    assert "still not sent" in ai.prompts[1] and "left the box" in ai.prompts[2]


class FakeTools:
    def __init__(self, files=(), answer="Press the red button"):
        self.files, self.answer, self.studied = list(files), answer, []

    def recall(self, goal):
        return ["# Old note\nTurn it off and on"]

    def taught(self, goal):
        return ["To open my homework, open Documents first"]

    def find_file(self, name):
        return self.files

    def look_up(self, query):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def study(self, query):
        self.studied.append(query)


@pytest.mark.parametrize("goal,finishes,quick", [
    ("make a folder called Trip", True, True), ("make a folder called Trip", False, False),
    ("make a folder called Trip and open Notepad", True, False)])
def test_a_direct_command_can_finish_at_once(goal, finishes, quick):
    tools, ai, hands = FakeTools(), FakeAI(step("make_folder", name="Trip", finishes=finishes), DONE), FakeHands()
    tools.command = lambda hands, action, path: "Checked: I made the folder Desktop/Trip."
    reply = Agent(hands, ai, lambda q: "ok", lambda s: None, tools=tools).run(goal)
    assert reply == ("I made the folder Desktop/Trip." if quick else "All done")


def test_direct_commands_use_the_file_that_was_found(tmp_path):
    tools, got = FakeTools([tmp_path / "a.txt"]), []
    tools.command = lambda hands, action, path: got.append(path) or "Checked: I moved a.txt."
    run_with(tools, FakeAI(step("find_file", name="a"), step("move", file_id=1, place="desktop", finishes=True)))
    assert got == [tmp_path / "a.txt"]


OWN = "\n(The owner's own words: \u0b8e\u0ba9\u0bcd chat-\u0b95\u0bcd\u0b95\u0bc1 message \u0b85\u0ba9\u0bc1\u0baa\u0bcd\u0baa\u0bc1)"


@pytest.mark.parametrize("goal,who,missing", [
    ("Send a message to my own chat", "my own chat", True), ("send a message to my own chat" + OWN, "my own chat", True),
    ("Open WhatsApp and send Asha a message.", "Asha", True), ("message Asha K", "Asha K", True),
    ("send hi to my own chat", "my own chat", False), ("tell Asha I am late", "Asha", False),
    ("Send a message to my own chat\nbuy milk", "my own chat", False), ("wish Asha happy birthday", "Asha", False)])
def test_notices_when_the_message_is_missing(goal, who, missing):
    assert message_missing(goal, who) is missing


@pytest.mark.parametrize("first", [{"text": "hi"}, {}])
def test_asks_what_to_write_instead_of_making_it_up(first):
    asked, hands = [], FakeHands()
    ai = FakeAI(step("send_message", name="my own chat", **first), step("send_message", name="my own chat", text="buy milk"), DONE)
    Agent(hands, ai, lambda q: asked.append(q) or "buy milk", lambda s: None).run("send a message to my own chat")
    assert asked == ["What should I write in your own chat?"] and hands.done == ["send_message"]
    assert "The owner answered: buy milk" in ai.prompts[1]


def test_thinks_longer_and_uses_the_smart_model_only_when_stuck(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    asked = []

    def post(url, body, headers):
        asked.append((url.split("/")[-1].split(":")[0], body["generationConfig"]["thinkingConfig"]["thinkingLevel"]))
        return 200, {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}, {}

    ai = gemini.Gemini([PRO], post=post, smart="smart", thinking="medium")
    ai.decide("s", "t", None, {}, StopSwitch())
    ai.decide("s", "t", None, {}, StopSwitch(), hard=True)
    ai.listen("s", b"", {}, StopSwitch())
    assert asked == [(PRO, "medium"), ("smart", "medium"), (PRO, "minimal")]

    hard = []
    fake = FakeAI(CLICK, CLICK, DONE)
    real = fake.decide
    fake.decide = lambda *a, hard_seen=hard, hard=False, **k: hard_seen.append(hard) or real(*a, **k)
    run(fake, FakeHands(static=True))
    assert hard[:3] == [False, True, True]


def test_a_sent_message_ends_a_simple_task(monkeypatch):
    for goal, quick in (("send hi to my own chat", True), ("send hi to my own chat and open Notepad", False)):
        hands, ai = FakeHands(), FakeAI(step("send_message", name="my own chat", text="hi"), DONE)
        monkeypatch.setattr(hands, "perform", lambda action, seen: "The message left the box.")
        reply = Agent(hands, ai, lambda q: "ok", lambda s: None).run(goal)
        assert reply == ("I sent the message to your own chat." if quick else "All done") and len(ai.prompts) == 1 + (not quick)


def test_a_request_that_hangs_is_sent_again(monkeypatch):
    switch, tries = StopSwitch(), []
    monkeypatch.setattr(switch, "sleep", lambda seconds: None)

    def send():
        tries.append(1)
        if len(tries) < 3:
            raise base.Unavailable("no answer")
        return 200, {}, {}

    assert base.post_patiently(send, switch)[0] == 200
    with pytest.raises(base.Unavailable):
        base.post_patiently(lambda: (_ for _ in ()).throw(base.Unavailable("down")), switch)
    codes = [503, 503, 200]
    assert base.post_patiently(lambda: (codes.pop(0), {}, {}), switch)[0] == 503 and len(codes) == 1


def test_answering_for_the_owner_ends_the_task():
    tools, asked = FakeTools(), []
    tools.reply_for_me = lambda hands, who, goal, lessons: asked.append((who, goal)) or "I stopped answering Asha."
    reply, hands = run_with(tools, FakeAI(step("reply_for_me", name="Asha")))
    assert reply == "I stopped answering Asha." and asked == [("Asha", "test goal")] and not hands.done


def run_with(tools, ai, hands=None):
    hands = hands or FakeHands()
    return Agent(hands, ai, lambda q: "ok", lambda s: None, tools=tools).run("test goal"), hands


def step(action, **fields):
    return {"reason": "x", "action": action, "risk": "low", **fields}


def test_find_and_attach_a_file():
    hands, attached = FakeHands(), []
    hands.attach = lambda path, seen: attached.append(path)
    ai = FakeAI(step("attach_file", file_id=1), step("find_file", name="report"), step("attach_file", file_id=2), DONE)
    run_with(FakeTools([Path("/docs/a report.pdf"), Path("/old/report.pdf")]), ai, hands)
    assert attached == [Path("/old/report.pdf")]
    assert "Use find_file first" in ai.prompts[1] and "2. report.pdf (in old)" in ai.prompts[2]


def test_send_a_file():
    hands, sent = FakeHands(), []
    hands.send_file = lambda path, who: sent.append((path, who)) or "Pressed."
    ai = FakeAI(step("find_file", name="plan"), step("send_file", file_id=1, name="Asha"), DONE)
    assert run_with(FakeTools([Path("/docs/plan.md")]), ai, hands)[0] == "All done"
    assert sent == [(Path("/docs/plan.md"), "Asha")] and "Pressed." in ai.prompts[2]


def test_look_up_notes_and_study():
    ai = FakeAI(step("look_up", query="How?"), DONE)
    assert run_with(FakeTools(), ai)[0] == "All done"
    assert "Old note" in ai.prompts[0] and "Press the red button" in ai.prompts[1]
    ai = FakeAI(step("look_up", query="How?"), DONE)
    run_with(FakeTools(answer=ProviderError("No search.")), ai)
    assert "search in the browser instead" in ai.prompts[1]
    tools = FakeTools()
    reply, hands = run_with(tools, FakeAI(step("study", query="Why is the sky blue?")))
    assert "looking that up" in reply and tools.studied == ["Why is the sky blue?"] and not hands.done


def test_picture_is_optional_only_when_names_are_enough():
    many = [Control(i, "Button", f"B{i}", (0, 0, 9, 9)) for i in range(1, 12)]
    typing = {"reason": "x", "action": "type_text", "text": "hi", "risk": "low"}
    ai = FakeAI(CLICK, typing, DONE)
    run(ai, FakeHands(seen=replace(SEEN, controls=many)))
    assert ai.optional == [False, True, False]
    ai = FakeAI(CLICK, DONE)
    run(ai, FakeHands(seen=replace(SEEN, controls=many, window=WindowInfo("News", "chrome.exe", 1))))
    assert ai.optional == [False, False]


def test_blinking_cursor_is_not_a_change():
    before = Image.new("RGB", (200, 100), "white")
    cursor, word = before.copy(), before.copy()
    cursor.paste("black", (10, 10, 11, 30))
    word.paste("black", (10, 10, 40, 30))
    assert looks_same(before, cursor) and not looks_same(before, word)


def test_stop_key_ends_the_loop():
    hands = FakeHands()
    hands.perform = lambda action, seen: hands.switch.stop()
    with pytest.raises(Stopped):
        run(FakeAI(CLICK), hands)


# ---- Gemini ----
def good(answer):
    return 200, {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True},
                                                       {"text": json.dumps(answer)}]}}]}, {}


def limit(kind, delay="0s"):
    return 429, {"error": {"message": "quota", "details": [
        {"violations": [{"quotaId": f"GenerateRequests{kind}PerProjectPerModel-FreeTier"}]}, {"retryDelay": delay}]}}, {}


@pytest.fixture
def ask_gemini(monkeypatch):
    monkeypatch.setattr(StopSwitch, "sleep", lambda self, seconds: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def ask(*answers):
        calls, answers = [], list(answers)

        def post(url, body, headers):
            assert headers == {"x-goog-api-key": "test-key"}
            calls.append((url, body))
            return answers.pop(0)

        ai = gemini.Gemini(["first", "second"], post=post)
        ask.calls = calls
        return ai.decide("rules", "goal", SEEN.image, SCHEMA, StopSwitch())
    return ask


def test_gemini_request_and_answer(ask_gemini):
    assert ask_gemini(good(DONE)) == DONE
    url, body = ask_gemini.calls[0]
    assert "/first:generateContent" in url and "test-key" not in url + json.dumps(body)
    assert body["contents"][0]["parts"][1]["inlineData"]["mimeType"] == "image/jpeg"


def test_gemini_listens(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    bodies = []
    ai = gemini.Gemini(["first"], post=lambda url, body, headers: bodies.append(body) or good({"heard": "hi"}))
    assert ai.listen("rules", b"RIFF", SCHEMA, StopSwitch()) == {"heard": "hi"}
    assert bodies[0]["contents"][0]["parts"] == [{"inlineData": {"mimeType": "audio/wav", "data": "UklGRg=="}}]


def test_gemini_limits(ask_gemini):
    assert ask_gemini(limit("PerDay"), good(DONE)) == DONE
    assert "/second:" in ask_gemini.calls[1][0]
    assert ask_gemini(limit("PerMinute"), good(DONE)) == DONE
    assert "/first:" in ask_gemini.calls[1][0]
    with pytest.raises(ProviderError, match="limit for today"):
        ask_gemini(limit("PerDay"), limit("PerDay"))


@pytest.mark.parametrize("answers,words", [
    ([(400, {"error": {"message": "API key not valid"}}, {})], "did not accept"),
    ([(503, {}, {})] * 4, "available"),
    ([(400, {"error": {"message": "bad field"}}, {})], "error 400"),
    ([(200, {"promptFeedback": {"blockReason": "SAFETY"}}, {})], "safety"),
])
def test_gemini_problems(ask_gemini, answers, words):
    with pytest.raises(ProviderError, match=words):
        ask_gemini(*answers)


def test_missing_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="no Gemini key"):
        gemini.Gemini(["first"])


@pytest.mark.parametrize("status", [200, 429])
def test_real_web_request(monkeypatch, status):
    got = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got["key"] = self.headers["x-goog-api-key"]
            got["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(status)
            self.end_headers()
            self.wfile.write(b'{"ok": 1}')

        def log_message(self, *args):
            pass

    monkeypatch.setenv("no_proxy", "*")
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    answer = base.post(f"http://127.0.0.1:{server.server_port}/", {"a": 1}, {"x-goog-api-key": "k"})
    assert answer[:2] == (status, {"ok": 1})
    assert got == {"key": "k", "body": {"a": 1}}


# ---- Groq and switching between providers ----
def groq_says(answer, status=200, headers=None):
    if status != 200:
        return status, {"error": {"message": "problem"}}, headers or {}
    return 200, {"choices": [{"message": {"content": json.dumps(answer)}}]}, {}


@pytest.fixture
def ask_groq(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "groq-key")
    monkeypatch.setattr(StopSwitch, "sleep", lambda self, seconds: None)

    def ask(*answers, **options):
        answers, ask.calls = list(answers), []

        def post(url, body, headers):
            ask.calls.append(json.loads(json.dumps(body)))
            return answers.pop(0)

        return groq.Groq(["qwen"], post=post).decide("rules", "goal", SEEN.image, SCHEMA, StopSwitch(), **options)
    return ask


def test_groq_request_and_answer(ask_groq):
    assert ask_groq(groq_says({**DONE, "x": None, "keys": None})) == DONE
    body = ask_groq.calls[0]
    schema = body["response_format"]["json_schema"]["schema"]
    assert set(schema["required"]) == set(schema["properties"])
    assert schema["properties"]["x"]["type"] == ["number", "null"]
    assert schema["properties"]["action"]["type"] == "string"
    assert len(body["messages"][1]["content"]) == 2
    ask_groq(groq_says(DONE), picture_optional=True)
    assert len(ask_groq.calls[0]["messages"][1]["content"]) == 1


def test_groq_zeros_are_not_a_place_to_click(ask_groq):
    click = {"reason": "x", "action": "click", "risk": "low", "control_id": 0}
    assert "x" not in ask_groq(groq_says({**click, "x": 0, "y": 0}))
    answer = ask_groq(groq_says({**click, "x": 500, "y": 0}))
    assert "control_id" not in answer and answer["x"] == 500


def test_groq_falls_back_to_plain_json(ask_groq):
    assert ask_groq(groq_says(None, 400), groq_says(DONE)) == DONE
    assert ask_groq.calls[1]["response_format"] == {"type": "json_object"}
    assert "schema" in ask_groq.calls[1]["messages"][0]["content"]


def test_groq_limits(ask_groq):
    assert ask_groq(groq_says(None, 429, {"retry-after": "20"}), groq_says(DONE)) == DONE
    with pytest.raises(base.Unavailable, match="for today"):
        ask_groq(groq_says(None, 429, {"retry-after": "4000"}))


def test_backup_takes_over_and_says_so_once():
    class Broken(base.Provider):
        name = "Gemini"

        def decide(self, *args, **kwargs):
            raise base.Unavailable("Gemini's free limit for today is used up.")

    backup, told = FakeAI(DONE), []
    backup.name = "Groq"
    chain = base.Chain([Broken(), backup], told.append)
    for _ in range(2):
        assert chain.decide("s", "t", None, SCHEMA, StopSwitch()) == DONE
    assert told == ["Gemini's free limit for today is used up. Using Groq instead."]
    with pytest.raises(ProviderError):
        base.Chain([Broken()]).decide("s", "t", None, SCHEMA, StopSwitch())


def test_backup_without_a_key_is_skipped(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "a")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert [p.name for p in make_provider(load_config()).providers] == ["Gemini"]
    monkeypatch.setenv("GROQ_API_KEY", "b")
    assert [p.name for p in make_provider(load_config()).providers] == ["Gemini", "Groq"]


PRO, LITE = "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"


def test_what_is_left_of_the_free_limits(tmp_path):
    clock = [datetime(2026, 12, 23, 12, tzinfo=timezone.utc).timestamp()]
    usage = Usage(load_config(), tmp_path / "usage.json", lambda: clock[0])
    assert usage.left(PRO) == (500, True)
    assert "Gemini 3.5: about 500" in usage.text() and "search: about 100" in usage.text()
    for _ in range(3):
        usage.count(PRO)
    assert usage.left(PRO) == (497, True) and usage.left(LITE) == (500, True)
    usage.count(PRO, limit="20", used_up=True)
    assert usage.left(PRO) == (0, False) and "Gemini 3.5: 0  " in usage.text()
    clock[0] += 19 * 3600  # 7:00 the next morning in London is still 23:00 in California
    assert usage.left(PRO) == (0, False)
    clock[0] += 3600
    assert usage.left(PRO) == (500, True)


def test_groq_says_what_is_left(tmp_path):
    clock = [1_800_000_000.0]
    usage = Usage(load_config(), tmp_path / "usage.json", lambda: clock[0])
    usage.count("whisper-large-v3")
    assert usage.left("whisper-large-v3") == (100, True)
    usage.count("whisper-large-v3", headers={"x-ratelimit-remaining-requests": "1997", "x-ratelimit-reset-requests": "2m10.5s",
                                             "x-ratelimit-limit-requests": "2000"})
    assert usage.left("whisper-large-v3") == (1997, False) and "voice: 1997" in usage.text()
    clock[0] += 131
    assert usage.left("whisper-large-v3") == (2000, False)
    usage.count("whisper-large-v3", headers={})  # an answer without the numbers changes nothing
    assert usage.left("whisper-large-v3") == (2000, False)


@pytest.mark.parametrize("when,hour", [((2026, 3, 8, 9, 59), 1), ((2026, 3, 8, 10, 0), 3), ((2026, 7, 1, 7, 0), 0),
                                       ((2026, 11, 1, 8, 59), 1), ((2026, 11, 1, 9, 0), 1), ((2026, 12, 1, 8, 0), 0)])
def test_california_time(when, hour):
    assert _pacific(datetime(*when, tzinfo=timezone.utc).timestamp()).hour == hour


def test_providers_report_their_limits(monkeypatch):
    said = []
    refusal = {"error": {"message": "quota", "details": [{"violations": [
        {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "quotaValue": "500"}]}]}}
    answers = [(429, refusal, {}), (200, {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}, {})]
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    gemini.Gemini([PRO, LITE], lambda *a, **k: said.append((a, k)), lambda *a: answers.pop(0)).decide("s", "t", None, {}, StopSwitch())
    assert said == [((PRO,), {}), ((PRO,), {"limit": "500", "used_up": True}), ((LITE,), {})]



def test_lessons_are_kept_apart_from_notes():
    ai = FakeAI(DONE)
    run_with(FakeTools(), ai)
    lessons, notes = ai.prompts[0].index("Lessons from the owner"), ai.prompts[0].index("Your notes from earlier look-ups")
    assert lessons < ai.prompts[0].index("open Documents first") < notes < ai.prompts[0].index("Turn it off and on")


def test_a_click_that_worked_is_not_repeated_by_mistake():
    """From a real run: one Part was asked for, and three were made."""
    first, near = ({"reason": "x", "action": "click", "x": x, "y": 107, "risk": "low"} for x in (311, 313))
    ai = FakeAI(first, near, DONE)
    reply, hands = run(ai)
    assert reply == "All done" and hands.done == ["click"]
    assert "The window changed after it" in ai.prompts[1] and "so it worked" in ai.prompts[2]
    assert run(FakeAI(first, near, near, DONE))[1].done == ["click"] * 2  # it can insist, such as for 5 and 5 again
    assert run(FakeAI(first, {**near, "x": 600}, DONE))[1].done == ["click"] * 2


def test_what_was_there_before_does_not_count_as_done():
    """From a real run: it opened Studio, saw a Part from earlier, and said that it had added one."""
    opening = {"reason": "x", "action": "open_app", "name": "notepad", "risk": "low"}

    def work(goal, *answers):
        ai, hands = FakeAI(*answers), FakeHands()
        return Agent(hands, ai, lambda q: "", lambda s: None).run(goal), hands.done, ai

    reply, did, ai = work("insert a Part", opening, DONE, CLICK, DONE)
    assert reply == "All done" and did == ["open_app", "click"] and "you only opened or looked" in ai.prompts[2]
    assert work("insert a Part", opening, DONE, DONE)[:2] == ("All done", ["open_app"])  # only asked once
    hands = FakeHands(static=True)  # here a click changes nothing
    ai = FakeAI(opening, CLICK, DONE)
    Agent(hands, ai, lambda q: "", lambda s: None).run("insert a Part")
    assert "your steps had no effect" in ai.prompts[3]
    assert len(work("open notepad", opening, DONE)[2].prompts) == 2  # nothing extra for this


def test_it_knows_whether_the_goal_was_reached():
    def worked(ai, hands=None):
        agent = Agent(hands or FakeHands(), ai, lambda q: "", lambda s: None, 4)
        agent.run("test goal")
        return agent.worked

    assert worked(FakeAI(CLICK, DONE))
    assert not worked(FakeAI(CLICK))  # too many steps
    assert not worked(FakeAI(CLICK), FakeHands(Declined("no")))
    assert not worked(FakeAI(DONE, verdicts=[False, False]))


def test_a_step_chosen_before_a_pause_is_not_done_after_it():
    hands = FakeHands()

    class AI(FakeAI):
        def decide(self, *args, **kwargs):
            answer = super().decide(*args, **kwargs)
            if len(self.prompts) == 1:
                hands.switch.pause()
                threading.Timer(0.1, hands.switch.resume).start()
            return answer

    ai = AI(CLICK, CLICK, DONE)
    Agent(hands, ai, lambda q: "", lambda s: None, 6).run("test goal")
    assert len(hands.done) == 1  # the first click was dropped, and it looked again


def test_as_one_of_several_tasks():
    ai, hands = FakeAI(step("type_text", text="Price: {result 1}"), DONE), FakeHands()
    agent = Agent(hands, ai, lambda q: "", lambda s: None, 5, FakeTools())
    agent.run("Write result 1 in Notepad", "find the price and write it in Notepad", "Task 2 of 2", ["5 rupees"])
    assert hands.last["text"] == "Price: 5 rupees" and hands.goal == "find the price and write it in Notepad"
    assert "Task 2 of 2" in ai.prompts[0] and "study" not in ai.schemas[0]["properties"]["action"]["enum"]
    assert "write_file" not in SCHEMA["properties"]["action"]["enum"]


def test_it_says_when_the_owner_said_no():
    agent = Agent(FakeHands(Declined("no")), FakeAI(CLICK), lambda q: "", lambda s: None, 5)
    agent.run("x")
    assert agent.owner_said_no

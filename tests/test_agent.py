"""The loop and the Gemini connection, with the AI and the hands faked."""
import http.server
import json
import threading

import pytest
from PIL import Image

pytest.importorskip("pyautogui", exc_type=Exception)
from src.actions import Declined, Observation, Refused
from src.agent import SCHEMA, Agent
from src.controls import Control
from src.providers import ProviderError, gemini
from src.safety import Stopped, StopSwitch
from src.windows import WindowInfo

DONE = {"reason": "Finished", "action": "done", "summary": "All done", "risk": "low"}
CLICK = {"reason": "Open it", "action": "click", "control_id": 1, "risk": "low"}
SEEN = Observation(WindowInfo("Note", "notepad.exe", 1), [Control(1, "MenuItem", "File", (0, 0, 9, 9))],
                   Image.new("RGB", (20, 10)))


class FakeHands:
    apps = {"notepad": "notepad.exe"}

    def __init__(self, error=None, seen=SEEN):
        self.switch, self.done, self.error, self.seen = StopSwitch(), [], error, seen

    def observe(self):
        if self.seen is None:
            raise Refused("off limits")
        return self.seen

    def perform(self, action, seen):
        if self.error:
            raise self.error
        self.done.append(action["action"])


class FakeAI:
    def __init__(self, *answers):
        self.answers, self.prompts, self.images = list(answers), [], []

    def decide(self, system, text, image, schema, switch):
        self.prompts.append(text)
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
    assert "unusable" in reply and not hands.done


def test_endings():
    assert "25 steps" in run(FakeAI(CLICK))[0]
    assert "You said no" in run(FakeAI(CLICK), FakeHands(Declined("no")))[0]
    assert "stuck" in run(FakeAI(CLICK), FakeHands(Refused("covered")))[0]
    question = {"reason": "?", "action": "ask_user", "question": "Which colour?", "risk": "low"}
    ai = FakeAI(question, DONE)
    assert run(ai)[0] == "All done" and "The owner answered: blue" in ai.prompts[1]
    assert "needed an answer" in run(FakeAI(question), answer=None)[0]


def test_stop_key_ends_the_loop():
    hands = FakeHands()
    hands.perform = lambda action, seen: hands.switch.stop()
    with pytest.raises(Stopped):
        run(FakeAI(CLICK), hands)


# ---- Gemini ----
def good(answer):
    return 200, {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True},
                                                       {"text": json.dumps(answer)}]}}]}


def limit(kind, delay="0s"):
    return 429, {"error": {"message": "quota", "details": [
        {"violations": [{"quotaId": f"GenerateRequests{kind}PerProjectPerModel-FreeTier"}]}, {"retryDelay": delay}]}}


@pytest.fixture
def ask_gemini(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def ask(*answers):
        calls, answers = [], list(answers)

        def post(url, body, key):
            calls.append((url, body))
            return answers.pop(0)

        ai = gemini.Gemini(["first", "second"], post)
        ask.calls = calls
        return ai.decide("rules", "goal", SEEN.image, SCHEMA, StopSwitch())
    return ask


def test_gemini_request_and_answer(ask_gemini):
    assert ask_gemini(good(DONE)) == DONE
    url, body = ask_gemini.calls[0]
    assert "/first:generateContent" in url and "test-key" not in url + json.dumps(body)
    assert body["contents"][0]["parts"][1]["inlineData"]["mimeType"] == "image/jpeg"


def test_gemini_limits(ask_gemini):
    assert ask_gemini(limit("PerDay"), good(DONE)) == DONE
    assert "/second:" in ask_gemini.calls[1][0]
    assert ask_gemini(limit("PerMinute"), good(DONE)) == DONE
    assert "/first:" in ask_gemini.calls[1][0]
    with pytest.raises(ProviderError, match="limit for today"):
        ask_gemini(limit("PerDay"), limit("PerDay"))


@pytest.mark.parametrize("answers,words", [
    ([(400, {"error": {"message": "API key not valid"}})], "did not accept"),
    ([(503, {}), (503, {})], "available"),
    ([(400, {"error": {"message": "bad field"}})], "error 400"),
    ([(200, {"promptFeedback": {"blockReason": "SAFETY"}})], "safety"),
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
    assert gemini._post(f"http://127.0.0.1:{server.server_port}/", {"a": 1}, "k") == (status, {"ok": 1})
    assert got == {"key": "k", "body": {"a": 1}}

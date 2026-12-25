"""Voice, reply cards and drawings, with the microphone and Groq faked."""
import array
import http.server
import io
import threading
import time
import wave

import pytest

pytest.importorskip("pyautogui", exc_type=Exception)
from pynput.keyboard import Controller, Key

from src import voice
from src.main import Backflip
from src.providers import ProviderError
from src.safety import Stopped, StopSwitch

LOUD = array.array("h", [0, 9000, -9000, 0] * 4000).tobytes()  # one second
SETTINGS = {"model": "whisper", "languages": ["en"], "engine": "gemini"}


class FakeMicrophone:
    def __init__(self, callback):
        self.callback, self.open = callback, False

    def __enter__(self):
        self.open = True
        self.callback(LOUD, 16000, None, None)

    def __exit__(self, *error):
        self.open = False


def test_records_only_while_held():
    microphones, let_go = [], threading.Event()

    def open_microphone(callback):
        microphones.append(FakeMicrophone(callback))
        return microphones[0]

    threading.Timer(0.3, let_go.set).start()
    start = time.monotonic()
    assert voice.record(let_go, StopSwitch(), open_microphone=open_microphone) == LOUD
    assert 0.3 <= time.monotonic() - start < 1 and not microphones[0].open
    switch = StopSwitch()
    switch.stop()
    with pytest.raises(Stopped):
        voice.record(threading.Event(), switch, open_microphone=open_microphone)


def sound(seconds, level):
    return array.array("h", [level, -level] * int(8000 * seconds)).tobytes()


def hears(*parts, wait=0.4, ended=None, switch=None):
    """Plays the parts to the microphone at once and returns what was picked up."""
    class Microphone(FakeMicrophone):
        def __enter__(self):
            data = b"".join(parts)
            for i in range(0, len(data), 1000):
                self.callback(data[i:i + 1000], 500, None, None)

    return voice.hear(ended or threading.Event(), switch or StopSwitch(), wait, open_microphone=Microphone)


def test_hears_one_command_at_a_time():
    quiet, speech = sound(2, 60), sound(1, 3000)
    heard = hears(quiet, speech, sound(0.5, 60), speech, quiet, speech)  # a short pause does not end it
    seconds = len(heard) / 2 / 16000
    assert 3.5 < seconds < 4.5  # some quiet before it, 2.5 seconds, and the pause that ended it
    assert not voice.is_silent(heard)
    assert hears(quiet) is None and hears(quiet, sound(0.1, 9000), quiet) is None  # nothing, and a click
    assert hears(sound(10, 100), sound(20, 280)) is None  # a fan
    assert 29 < len(hears(sound(40, 3000))) / 2 / 16000 < 31  # it never records for ever


def test_listening_can_be_ended():
    ended, switch = threading.Event(), StopSwitch()
    threading.Timer(0.2, ended.set).start()
    start = time.monotonic()
    assert hears(wait=60, ended=ended) is None and time.monotonic() - start < 1
    switch.stop()
    with pytest.raises(Stopped):
        hears(wait=60, switch=switch)


def test_silence():
    assert voice.is_silent(b"") and voice.is_silent(LOUD[:2000])
    assert voice.is_silent(array.array("h", [20, -20] * 16000).tobytes())
    assert not voice.is_silent(LOUD)


def test_upload(monkeypatch):
    got = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got["type"], got["auth"] = self.headers["Content-Type"], self.headers["Authorization"]
            got["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"text": " open notepad "}')

        def log_message(self, *args):
            pass

    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("GROQ_API_KEY", "groq-key")
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    monkeypatch.setattr(voice, "URL", f"http://127.0.0.1:{server.server_port}/")
    assert voice.to_text(LOUD, SETTINGS, StopSwitch()) == ("open notepad", "en")
    assert got["auth"] == "Bearer groq-key"
    # Read the upload back with Python's own reader, to be sure that it is well formed.
    from email.parser import BytesParser
    parts = BytesParser().parsebytes(b"Content-Type: " + got["type"].encode() + b"\r\n\r\n" + got["body"]).get_payload()
    found = {p.get_param("name", header="content-disposition"): p.get_payload(decode=True) for p in parts}
    assert found["model"] == b"whisper" and found["language"] == b"en"
    with wave.open(io.BytesIO(found["file"])) as sound:
        assert (sound.getframerate(), sound.getnchannels(), sound.readframes(99999)) == (16000, 1, LOUD)


@pytest.mark.parametrize("heard,tries", [("English", 1), ("Tamil", 1), ("ta", 1), ("Malayalam", 2)])
def test_english_or_tamil(monkeypatch, heard, tries):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    asked = []

    def upload(url, fields, wav, key):
        asked.append(fields.get("language"))
        return 200, {"text": "நோட்பேட் திற", "language": "Tamil" if fields.get("language") else heard}, {}

    settings = {**SETTINGS, "languages": ["en", "ta"]}
    assert voice.to_text(LOUD, settings, StopSwitch(), upload)[0] == "நோட்பேட் திற"
    assert asked == [None, "ta"][:tries]


def test_voice_problems(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    for status, words in ((401, "did not accept"), (429, "free limit"), (400, "error 400")):
        with pytest.raises(ProviderError, match=words):
            voice.to_text(LOUD, SETTINGS, StopSwitch(), upload=lambda *a: (status, {}, {}))
    monkeypatch.delenv("GROQ_API_KEY")
    with pytest.raises(ProviderError, match="needs the Groq key"):
        voice.to_text(LOUD, SETTINGS, StopSwitch())


@pytest.fixture(scope="module")
def backflip():
    b = Backflip("classic")
    b.config["voice"]["run_after_seconds"] = 0.6
    b.talk_key.start()
    b.talk_key.wait()
    yield b
    b.talk_key.stop()
    b.app.close()


def pump(b, until, timeout=6):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        b.app.root.update()
        if until():
            return True
        time.sleep(0.005)
    return False


def words(window):
    found = []
    for child in window.winfo_children():
        if child.winfo_class() in ("Label", "Button"):
            found.append(child.cget("text"))
        found += words(child)
    return found


MIXED = {"heard": "Notepad open பண்ணு", "command": "Open Notepad", "clear": True}


class FakeGemini:
    def __init__(self, answer):
        self.answer = answer

    def listen(self, system, wav, schema, switch):
        assert wav[:4] == b"RIFF"
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_understands_mixed_speech(monkeypatch):
    heard = voice.understand(LOUD, SETTINGS, StopSwitch(), FakeGemini(MIXED))
    assert heard.clear and heard.goal.startswith("Open Notepad\n") and "பண்ணு" in heard.goal
    same = voice.understand(LOUD, SETTINGS, StopSwitch(), FakeGemini({**MIXED, "heard": "open notepad."}))
    assert same.goal == "Open Notepad"
    assert not voice.understand(LOUD, SETTINGS, StopSwitch(), FakeGemini({"heard": "", "command": "", "clear": True})).words


@pytest.mark.parametrize("language,clear", [("english", True), ("tamil", False)])
def test_groq_takes_over_and_tamil_needs_an_ok(monkeypatch, language, clear):
    monkeypatch.setattr(voice, "to_text", lambda sound, settings, switch, count=None: ("open notepad", language))
    for gemini in (FakeGemini(ProviderError("limit")), FakeGemini(ValueError("not JSON")), None):
        heard = voice.understand(LOUD, SETTINGS, StopSwitch(), gemini)
        assert (heard.command, heard.clear) == ("open notepad", clear)


@pytest.mark.parametrize("clear,choice,runs", [(True, "wait", True), (True, "Cancel", False), (True, "Edit", False),
                                               (False, "Run", True), (False, "Cancel", False)])
def test_hold_speak_and_run(backflip, monkeypatch, clear, choice, runs):
    ran = []
    monkeypatch.setattr(backflip, "provider", type("P", (), {"providers": [FakeGemini({**MIXED, "clear": clear})]})())
    monkeypatch.setattr(voice, "record", lambda let_go, switch: let_go.wait(3) and LOUD)
    monkeypatch.setattr(backflip, "_work_on", lambda goal: ran.append(goal) or "Backflip: Notepad is open")
    card, keys = backflip.app.card, Controller()
    with keys.pressed(Key.ctrl), keys.pressed(Key.alt), keys.pressed(Key.space):
        assert pump(backflip, lambda: "Listening" in backflip.app.banner_text.cget("text"))
    assert pump(backflip, lambda: card.window and any("Open Notepad" in w and "பண்ணு" in w for w in words(card.window)))
    if not clear:
        assert not pump(backflip, lambda: ran, 1)  # it waits for an answer
    if choice != "wait":
        def find(window):
            for child in window.winfo_children():
                if child.winfo_class() == "Button" and child.cget("text") == choice:
                    return child
                if found := find(child):
                    return found
        find(card.window).invoke()
    assert pump(backflip, lambda: not backflip.worker.is_alive())
    pump(backflip, lambda: False, 0.2)
    assert bool(ran) is runs
    if runs:
        assert "Notepad is open" in words(card.window)
    if choice == "Edit":
        assert backflip.app.entry.get() == "Open Notepad"
    card.close()


def test_open_microphone_ignores_other_talk(monkeypatch):
    for answer, mine in (({**MIXED, "for_me": True}, True), ({**MIXED, "for_me": False}, False), (MIXED, False)):
        assert voice.understand(LOUD, SETTINGS, StopSwitch(), FakeGemini(answer), live=True).for_me is mine
    monkeypatch.setattr(voice, "to_text", lambda sound, settings, switch, count=None: ("open notepad", "english"))
    assert not voice.understand(LOUD, SETTINGS, StopSwitch(), None, live=True).clear  # Whisper cannot tell


def test_listen_button_runs_one_command_after_another(backflip, monkeypatch):
    from src.safety import MOVED
    said, ran, heard_by = ["blah", "open notepad", "open calculator", "stop listening"], [], []

    def hear(ended, switch, wait_seconds):
        if len(ran) == 2 and not heard_by:  # let the owner type one in between
            heard_by.append(1)
            assert ended.wait(3)
            return None
        return said.pop(0).encode()

    def understand(sound, settings, switch, gemini, count, live, names, before):
        text = sound.decode()
        return voice.Heard(text, text, True, text != "blah")

    def work_on(goal):
        ran.append(goal)
        if goal == "open calculator":
            backflip.switch.stop(MOVED)
            backflip.switch.check()
        return f"Backflip: did {goal}"

    monkeypatch.setattr(voice, "hear", hear)
    monkeypatch.setattr(voice, "understand", understand)
    monkeypatch.setattr(backflip, "provider", type("P", (), {"providers": []})())
    monkeypatch.setattr(backflip, "_work_on", work_on)
    monkeypatch.setattr("src.main.PROBABLY_FOR_ME", 0)
    backflip.app.listen.invoke()
    assert pump(backflip, lambda: backflip.app.listen.cget("text") == "Stop listening")
    assert pump(backflip, lambda: heard_by and backflip.waiting)
    assert ran == ["open notepad", "open calculator"] and backflip.live  # moving the mouse only ended the task
    assert "blah" not in backflip.app.output.get("1.0", "end")
    backflip.on_command("typed one")
    assert pump(backflip, lambda: not backflip.worker.is_alive())
    assert ran[-1] == "typed one"
    assert pump(backflip, lambda: backflip.app.listen.cget("text") == "Listen") and not backflip.live
    assert pump(backflip, lambda: "I stopped listening" in backflip.app.output.get("1.0", "end"))
    backflip.app.card.close()


@pytest.mark.parametrize("how", ["button", "stop key", "nobody speaks", "no AI"])
def test_ways_listening_ends(backflip, monkeypatch, how):
    monkeypatch.setitem(backflip.config["voice"], "live_minutes", 0.005 if how == "nobody speaks" else 5)

    def hear(ended, switch, wait_seconds):
        if how == "no AI":
            return b"x"
        for _ in range(100):
            if ended.wait(0.05) or wait_seconds < 1:
                return None
            switch.check()

    def understand(*args, **more):
        raise ProviderError("The free limit is reached.")

    monkeypatch.setattr(voice, "hear", hear)
    monkeypatch.setattr(voice, "understand", understand)
    monkeypatch.setattr(backflip, "provider", type("P", (), {"providers": []})())
    backflip.app.listen.invoke()
    if how in ("button", "stop key"):
        assert pump(backflip, lambda: backflip.waiting)
        backflip.app.listen.invoke() if how == "button" else backflip.stop()
    assert pump(backflip, lambda: not backflip.worker.is_alive() and backflip.app.listen.cget("text") == "Listen")
    assert not backflip.live and not backflip.waiting
    backflip.app.card.close()


def test_silence_is_not_sent(backflip, monkeypatch):
    monkeypatch.setattr(voice, "record", lambda let_go, switch: b"")
    monkeypatch.setattr(voice, "understand", lambda *a, **more: pytest.fail("sent silence"))
    backflip.on_talk(True)
    backflip.on_talk(False)
    assert pump(backflip, lambda: backflip.app.card.window)
    assert any("didn't hear" in w for w in words(backflip.app.card.window))


@pytest.mark.parametrize("shape", ["circle", "box", "arrow"])
def test_drawings_go_away(backflip, shape):
    from src.ui import classic_overlay as overlay
    window = overlay.draw(backflip.app.root, (300, 300, 400, 330), shape, "Click here", "Arial", seconds=0.2)
    backflip.app.root.update()
    assert window.winfo_viewable()
    assert (window.winfo_rootx(), window.winfo_rooty()) == (286, 286)
    assert pump(backflip, lambda: not window.winfo_exists(), 2)


def test_study_leaves_room_for_the_next_command(backflip, monkeypatch):
    from src.research import Researcher
    finish, stopped = threading.Event(), []

    def look_up(self, question, switch):
        while not finish.wait(0.02):
            try:
                switch.check()
            except Stopped:
                stopped.append(question)
                raise
        return "Because of the light"

    monkeypatch.setattr(Researcher, "look_up", look_up)
    backflip.study("Why is the sky blue?")
    backflip.start_task("Other", lambda: "Backflip: other task done")
    assert pump(backflip, lambda: "other task done" in backflip.app.output.get("1.0", "end"))
    assert len(backflip.studies) == 1
    finish.set()
    assert pump(backflip, lambda: backflip.app.card.window and "Because of the light" in words(backflip.app.card.window))
    finish.clear()
    backflip.study("Second")
    backflip.stop()
    assert pump(backflip, lambda: stopped == ["Second"] and not backflip.studies)


@pytest.mark.parametrize("said,answer", [
    ("Yes.", True), ("Yes, yes!", True), ("Send it.", True), ("Yes, send it please.", True), ("No.", False),
    ("Don\u2019t send it", False), ("Stop.", "stop"), ("Yes I saw that film", None), ("Thank you.", None), ("", None),
    ("yes \u0b9a\u0bb0\u0bbf", None), ("Send it to Ravi", None), ("Say that I'll come at six", None),
    ("Okay, send it.", True), ("Yeah.", True), ("Ok, send the message", True), ("Anuppu", True), ("Not now", False),
    ("You can", None), ("it", None), ("No, send it to him", None), ("Do not send the message", False)])
def test_only_a_plain_yes_counts(said, answer):
    assert voice.yes_or_no(said) == answer
    if answer is not None:
        assert voice.yes_no_or_change(said) == answer
    assert voice.yes_no_or_change("Say that I'll come at six.") == "Say that I'll come at six."
    assert voice.yes_no_or_change("What a nice day") is None


@pytest.mark.parametrize("texts,expected", [(["What a day", "Yes."], True), (["No."], False), (["blah"], None)])
def test_answer_by_voice_closes_the_popup(backflip, monkeypatch, texts, expected):
    texts, result = list(texts), []

    def hear(ended, switch, wait_seconds, **more):
        if texts:
            return texts.pop(0).encode()
        ended.wait(5)

    monkeypatch.setattr(voice, "hear", hear)
    monkeypatch.setattr(voice, "to_text", lambda sound, settings, switch, count: (sound.decode(), "english"))
    thread = threading.Thread(target=lambda: result.append(backflip.ask_aloud("Send it?")), daemon=True)
    thread.start()
    if expected is None:
        assert pump(backflip, lambda: backflip.app._confirm) and not pump(backflip, lambda: result, 0.5)
        assert any("I'm listening" in w for w in words(backflip.app._confirm[0]))
        backflip.app._confirm[1](True)  # clicking still works
        expected = True
    assert pump(backflip, lambda: not thread.is_alive())
    assert result == [expected] and pump(backflip, lambda: backflip.app._confirm is None)


def test_popup_still_works_without_a_microphone(backflip, monkeypatch):
    def broken(*args, **more):
        raise ProviderError("No microphone.")

    result = []
    monkeypatch.setattr(voice, "hear", broken)
    thread = threading.Thread(target=lambda: result.append(backflip.ask_aloud("Send it?")), daemon=True)
    thread.start()
    assert pump(backflip, lambda: "please click" in backflip.app.output.get("1.0", "end") and backflip.app._confirm)
    backflip.app._confirm[1](False)
    assert pump(backflip, lambda: result == [False])


def answer(text, clear=True, for_me=True):
    return {"heard": text, "answer": text, "clear": clear, "for_me": for_me}


@pytest.mark.parametrize("heard,expected,shown", [
    ([answer("at six")], "at six", [("at six", 4)]),
    ([answer("at six"), answer("no, at seven")], "no, at seven", [("at six", 4), ("no, at seven", 4)]),
    ([answer("at sicks", clear=False), answer("Yes.")], "at sicks", [("at sicks", None)]),
    ([answer("at six"), answer("No."), answer("at ten")], "at ten", [("at six", 4), ("", None), ("at ten", 4)]),
    ([answer("Yes.")], "Yes.", [("Yes.", 4)]),  # the question itself can be a yes or no question
    ([answer("Cancel.")], "", []),
    ([answer("news on TV", for_me=False)], None, []),
    ([answer("at six"), answer("talk", for_me=False)], None, [("at six", 4), ("at six", None)]),  # then silence is no yes
])
def test_answers_in_words(monkeypatch, heard, expected, shown):
    heard, offered, ended = list(heard), [], threading.Event()
    settings = {**SETTINGS, "engine": "gemini", "run_after_seconds": 4}

    def hear(ended, switch, wait, **more):
        if heard:
            return LOUD
        if wait == 600:
            ended.set()

    gemini = type("G", (), {"listen": lambda self, system, wav, schema, switch: "When?" in system and heard.pop(0)})()
    monkeypatch.setattr(voice, "hear", hear)
    said = voice.hear_words(ended, lambda *what: offered.append(what), "When?", settings, StopSwitch(), gemini, None)
    assert said == expected and offered == shown


def test_backup_voice_needs_a_yes(monkeypatch):
    monkeypatch.setattr(voice, "to_text", lambda sound, settings, switch, count=None: ("at six", "english"))
    heard = voice.understand_answer(LOUD, "When?", SETTINGS, StopSwitch(), FakeGemini(ProviderError("limit")), None)
    assert heard.command == "at six" and not heard.clear and heard.for_me


@pytest.mark.parametrize("how", ["voice", "typing"])
def test_question_popup_listens(backflip, monkeypatch, how):
    result, go = [], threading.Event()

    def hear_words(ended, offer, question, *rest):
        offer("at six", 4)
        while not ended.wait(0.02):
            if go.is_set():
                return "at six"

    monkeypatch.setattr(voice, "hear_words", hear_words)
    monkeypatch.setattr(backflip, "provider", type("P", (), {"providers": []})())
    thread = threading.Thread(target=lambda: result.append(backflip.ask_text_aloud("When?")), daemon=True)
    thread.start()
    app = backflip.app
    assert pump(backflip, lambda: app._confirm and app.answer_box.get() == "at six")
    assert "4 seconds" in app.hint.cget("text")
    if how == "voice":
        go.set()
    else:
        app.answer_box.focus_force()
        app.answer_box.event_generate("<Key>", keysym="x")
        assert pump(backflip, lambda: "Press Enter" in app.hint.cget("text"))
        go.set()
        assert not pump(backflip, lambda: result, 0.4)  # what was heard no longer counts
        app.answer_box.delete(0, "end")
        app.answer_box.insert(0, "at nine")
        app.answer_box.event_generate("<Return>")
    assert pump(backflip, lambda: not thread.is_alive())
    assert result == ["at six" if how == "voice" else "at nine"]
    assert pump(backflip, lambda: app._confirm is None)


@pytest.mark.parametrize("said,answer", [("Yes, delete it.", True), ("Yes delete", True), ("Yes, please delete them", True), ("Yes.", None),
                                         ("Delete it.", None), ("Yes, close it", None), ("No.", False), ("Stop", False),
                                         ("Don't delete it, yes", None), ("yes \u0b9a\u0bb0\u0bbf delete", None)])
def test_risky_steps_need_more_than_yes(said, answer):
    assert voice.yes_with("delete")(said) is answer


@pytest.mark.parametrize("question,phrase", [
    ("I want to move this to the Recycle Bin:\n\nDesktop/a", "yes, delete it"), ("I want to close:\n\n- Delete me", "yes, close it"),
    ('In Shop, I want to click "Buy".', "yes, do it"), ('Pretend I am about to delete "test.txt". Go ahead?', "yes, delete it")])
def test_each_risky_popup_says_what_to_say(backflip, monkeypatch, question, phrase):
    said, result = ["Yes.", phrase], []

    def hear(ended, switch, wait_seconds, **more):
        return said.pop(0).encode() if said else ended.wait(5) and None

    monkeypatch.setattr(voice, "hear", hear)
    monkeypatch.setattr(voice, "to_text", lambda sound, settings, switch, count: (sound.decode(), "english"))
    shown = []
    monkeypatch.setattr(backflip.app, "set_active", shown.append)
    real = backflip.app.ask
    monkeypatch.setattr(backflip.app, "ask", lambda text, listen: shown.append(text) or real(text, listen))
    thread = threading.Thread(target=lambda: result.append(backflip.ask_carefully(question)), daemon=True)
    thread.start()
    assert pump(backflip, lambda: not thread.is_alive())
    assert result == [True] and all(phrase in text for text in shown) and len(shown) == 2


@pytest.mark.parametrize("said,clear,runs", [("Yes.", False, True), ("Run it.", False, True), ("No.", True, False), ("blah", False, False)])
def test_the_card_listens_too(backflip, monkeypatch, said, clear, runs):
    said = [said]

    def hear(ended, switch, wait_seconds, busy=None, **more):
        if said:
            busy.set()
            time.sleep(1)  # longer than the card would wait
            return said.pop(0).encode()
        ended.wait(5)

    monkeypatch.setattr(voice, "hear", hear)
    monkeypatch.setattr(voice, "to_text", lambda sound, settings, switch, count: (sound.decode(), "english"))
    result = []
    heard = voice.Heard("open notepad", "open notepad", clear)
    thread = threading.Thread(target=lambda: result.append(backflip.app.show_heard(
        heard, 0.6, StopSwitch(), 0.6, lambda ended, busy: backflip._hear_answer(ended, voice.run_or_not, busy))), daemon=True)
    thread.start()
    assert pump(backflip, lambda: not thread.is_alive())
    assert result == ["run" if runs else "cancel"]

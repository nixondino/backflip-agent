"""Spoken answers, talking without a task, and reading words in pictures."""
import threading
import time

import pytest

pytest.importorskip("pyautogui", exc_type=Exception)
from PIL import Image, ImageDraw, ImageFont

from src import ocr, voice
from src.controls import Control
from src.core.planner import Planner, may_be_talk
from src.documents import reader
from src.safety import StopSwitch
from src.speaking import LONGEST, Speaker, spoken_form
from src.windows import ON_WINDOWS


class FakeVoice:
    """Speaks for as long as `length` says."""
    said, stopped, length = [], [], 0.2

    def __init__(self, settings):
        pass

    def start(self, text):
        self.said.append(text)
        self.end = time.monotonic() + self.length

    def finished(self, seconds):
        time.sleep(0.01)
        return time.monotonic() > self.end

    def stop(self):
        self.stopped.append(1)


@pytest.fixture
def speaker(monkeypatch):
    monkeypatch.setattr(FakeVoice, "said", [])
    monkeypatch.setattr(FakeVoice, "stopped", [])
    monkeypatch.setattr("src.speaking.TAIL", 0.1)
    return Speaker({}, FakeVoice)


def until(check, seconds=3):
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        time.sleep(0.01)
    return check()


@pytest.mark.parametrize("text,said", [
    ("Backflip: Notepad is open", "Notepad is open."),
    ("**Chennai** is [31°](https://a.in/x) now.\nSources: https://a.in", "Chennai is 31° now."),
    ("- Tea\n- Rice\n1. Salt", "Tea. Rice. Salt."),
    ("Saved 2 shops.\nName | Phone\nLotus | 5", "Saved 2 shops. The rest is on the screen."),
    ("I want to delete it.\n\nGo ahead?\n\nI'm listening: say \"yes, delete it\" or \"no\".", "I want to delete it. Go ahead?"),
    ("The password is tiger", "The rest is on the screen."), ("", "")])
def test_what_is_said_aloud(text, said):
    assert spoken_form(text) == said


def test_a_long_answer_is_cut_at_a_sentence():
    said = spoken_form("This is a sentence. " * 60)
    assert len(said) < LONGEST + 40 and said.endswith("sentence. The rest is on the screen.")


def test_it_speaks_and_a_new_answer_takes_over(speaker):
    speaker.say("One")
    assert speaker.sounding()  # at once, before there is any sound
    assert until(lambda: FakeVoice.said == ["One."])
    speaker.say("Two")
    assert until(lambda: FakeVoice.said == ["One.", "Two."]) and FakeVoice.stopped
    assert until(lambda: not speaker.sounding())


def test_stopping_and_turning_off(speaker, monkeypatch):
    monkeypatch.setattr(FakeVoice, "length", 30)
    speaker.say("A long story")
    assert until(lambda: FakeVoice.said)
    speaker.stop()
    assert until(lambda: not speaker.sounding(), 1)
    for _ in range(50):  # also when it is stopped before it begins
        speaker.say("Again")
        speaker.stop()
    assert until(lambda: not speaker.sounding(), 2)
    speaker.on = False
    speaker.say("Nothing")
    assert not speaker.sounding() and "Nothing." not in FakeVoice.said


def test_without_a_loudspeaker_the_microphone_still_works():
    told = []

    def broken(settings):
        raise OSError("no sound")

    speaker = Speaker({}, broken, told.append)
    speaker.say("Hello")
    assert until(lambda: told) and not speaker.sounding() and not speaker.on


def test_it_never_hears_itself(monkeypatch):
    """The microphone hears "yes, delete it" while Backflip speaks, and somebody else afterwards."""
    start = time.monotonic()
    monkeypatch.setattr(voice, "muted", lambda: time.monotonic() - start < 0.8)
    loud, quiet = b"\x00\x20" * voice.FRAME, b"\x00\x00" * voice.FRAME

    class Microphone:
        def __init__(self, callback):
            self.callback, self.over = callback, threading.Event()

        def __enter__(self):
            def work():
                for number in range(100):
                    now = time.monotonic() - start
                    self.callback(loud if now < 0.7 or 1.0 < now < 1.6 else quiet, 0, None, None)
                    if self.over.wait(0.05):
                        break
            threading.Thread(target=work, daemon=True).start()

        def __exit__(self, *_):
            self.over.set()

    sound = voice.hear(threading.Event(), StopSwitch(), 1.5, Microphone, pause=6)
    assert sound and sound.count(loud) <= 13 and time.monotonic() - start > 1.6
    assert voice.hear(threading.Event(), StopSwitch(), 0.3, lambda callback: Microphone(lambda *a: None)) is None


# ---- talking ----
class AI:
    def __init__(self, answer):
        self.answer, self.prompt = answer, ""

    def decide(self, system, text, image, schema, switch, **more):
        self.prompt = text
        return self.answer


def test_an_answer_without_a_task():
    planner = Planner(AI({"tasks": [], "reply": "Hello! What can I do?"}), StopSwitch())
    assert planner.plan("hi", [("Owner", "open Notepad")]) == [] and planner.reply == "Hello! What can I do?"
    assert "Now it is" in planner.provider.prompt and "Owner: open Notepad" in planner.provider.prompt
    both = Planner(AI({"tasks": [{"agent": "computer", "task": "Open Notepad"}], "reply": "I opened it"}), StopSwitch())
    assert len(both.plan("open Notepad")) == 1 and both.reply == ""  # it never says that it did something before it is done
    with pytest.raises(ValueError):
        Planner(AI({"tasks": [], "reply": " "}), StopSwitch()).plan("hi")


@pytest.mark.parametrize("goal,talk", [("What did you just do?", True), ("and tomorrow?", True), ("Thanks!", True), ("tell me a joke", True),
                                       ("open Notepad", False), ("send hello to my own chat", False), ("Whatsapp Asha", False)])
def test_what_may_be_talk(goal, talk):
    assert may_be_talk(goal) is talk


def test_a_follow_up_is_understood():
    asked = []

    class Gemini:
        def listen(self, system, wav, schema, switch):
            asked.append(system)
            return {"heard": "and tomorrow?", "command": "and tomorrow?", "clear": True, "for_me": True}

    settings = {"engine": "gemini"}
    heard = voice.understand(b"\x00\x20" * 9000, settings, StopSwitch(), Gemini(), live=True, before="Owner: weather today\nAssistant: 31 {degrees}")
    assert heard.for_me and "31 {degrees}" in asked[0] and "goes on with this conversation" in asked[0]
    voice.understand(b"\x00\x20" * 9000, settings, StopSwitch(), Gemini(), live=True)
    assert "conversation so far" not in asked[1]


# ---- words in pictures ----
def test_lines_are_split_at_gaps_and_scaled(monkeypatch):
    monkeypatch.setattr(ocr, "engine", lambda: "reader")
    sizes = []

    def recognize(engine, image):
        sizes.append(image.size)
        return [[("Save", (20, 10, 60, 30)), ("as", (66, 10, 80, 30)), ("Cancel", (200, 10, 260, 30))]]

    assert ocr.read(Image.new("RGB", (300, 100)), recognize) == [("Save as", (10, 5, 40, 15)), ("Cancel", (100, 5, 130, 15))]
    ocr.read(Image.new("RGB", (10000, 100)), recognize)
    assert sizes == [(600, 200), (5000, 50)]


def test_words_become_controls_that_can_be_clicked(monkeypatch):
    monkeypatch.setattr(ocr, "engine", lambda: "reader")
    monkeypatch.setattr(ocr, "read", lambda image: [("Play", (10, 5, 40, 15))])
    monkeypatch.setattr(ocr.screen, "capture", lambda rect, size: None)
    assert ocr.on_screen((100, 200, 900, 800), 4) == [Control(4, "Words", "Play", (110, 205, 140, 215))]
    monkeypatch.setattr(ocr, "read", lambda image: 1 / 0)
    assert ocr.on_screen((100, 200, 900, 800), 4) == []


def test_a_window_that_changes_nothing_but_the_reading_is_the_same():
    from src.actions import Observation
    from src.agents.computer_agent import _same
    picture = Image.new("RGB", (50, 50))
    before, now = (Observation("w", [Control(1, "Button", "OK", (0, 0, 5, 5)), Control(2, "Words", text, (9, 9, 20, 20))], picture) for text in ("P1ay", "Play"))
    assert _same(before, now)


def page(lines, size=(1200, 700)):
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    for number, line in enumerate(lines):
        draw.text((60, 60 + 90 * number), line, "black", ImageFont.load_default(44))
    return image


def test_scanned_pages(tmp_path, monkeypatch):
    page(["Rent"]).save(tmp_path / "scan.pdf")
    with pytest.raises(reader.CannotRead, match="pictures"):
        reader.read(tmp_path / "scan.pdf", pictures=False)
    monkeypatch.setattr(ocr, "engine", lambda: "reader")
    monkeypatch.setattr(ocr, "read", lambda image: [("Rent", (0, 0, 40, 10)), ("9000", (90, 1, 130, 11)), ("Paid", (0, 30, 40, 40))])
    assert reader.read(tmp_path / "scan.pdf") == "[Page 1]\nRent | 9000\nPaid"
    page(["x"]).save(tmp_path / "photo.jpg")
    assert reader.read(tmp_path / "photo.jpg") == "Rent | 9000\nPaid"
    monkeypatch.setattr(ocr, "engine", lambda: None)
    with pytest.raises(reader.CannotRead, match="no language"):
        reader.read(tmp_path / "photo.jpg")


# ---- the real parts of Windows ----
@pytest.mark.skipif(not ON_WINDOWS, reason="needs Windows")
def test_windows_reads_a_picture(tmp_path):
    if not ocr.engine():
        pytest.skip("this Windows has no language for reading pictures")
    found = {text: box for text, box in ocr.read(page(["Invoice 2741", "Total amount 4500", "Press Cancel"]))}
    assert "Invoice 2741" in found and "Total amount 4500" in found
    left, top, right, bottom = found["Invoice 2741"]
    assert 40 < left < 80 and 50 < top < 90 and 100 < bottom < 125
    page(["Invoice 2741"]).save(tmp_path / "scan.pdf")
    assert "Invoice 2741" in reader.read(tmp_path / "scan.pdf")


@pytest.mark.skipif(not ON_WINDOWS, reason="needs Windows")
def test_windows_speaks_into_memory():
    import comtypes.client

    from src.speaking import WindowsVoice
    memory = comtypes.client.CreateObject("SAPI.SpMemoryStream")
    speech = WindowsVoice({"speaking_rate": 1}, memory)
    speech.start("Hello, this is <Backflip>.")
    for _ in range(200):
        if speech.finished(0.1):
            break
    assert len(bytes(memory.GetData())) > 20000
    speech.start("This is stopped at once. " * 40)
    speech.stop()
    assert speech.finished(3)

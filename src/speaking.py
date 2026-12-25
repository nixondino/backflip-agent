"""Says answers aloud with the voices of Windows. The sound is made on this PC, and it can stop in the middle of a word."""
import logging
import re
import threading
import time

from .lessons import holds_secret
from .windows import ON_WINDOWS

log = logging.getLogger("backflip")
LONGEST = 380  # letters. More than that is better to read than to hear
MOST_SECONDS = 90  # after that something is wrong, and the microphone must work again
TAIL = 0.6  # seconds that a room needs to get quiet
NOW, INSTEAD, PLAIN = 1, 2, 16  # flags of Windows: do not wait, stop what is being said, no markup


def spoken_form(text):
    """What is said aloud: no links, tables or marks, and only the start of a long answer."""
    text = text.removeprefix("Backflip: ").split("\nSources:")[0].split("\n\nI'm listening")[0]
    lines, left_out = [], False
    for line in text.split("\n"):
        if " | " in line or holds_secret(line):
            left_out = True
            continue
        line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"\(?https?://\S+", "", line)
        line = re.sub(r"^\s*(?:[-*•✓✗–#>]+|\d+\.)\s+", "", line)
        line = re.sub(r"[*_`#]{1,3}(?=\S)|(?<=\S)[*_`#]{1,3}", "", line).strip()
        if line:
            lines.append(line if line[-1] in ".!?:,;" else line + ".")
    said = " ".join(lines)
    if len(said) > LONGEST:
        cut = max(said.rfind(mark, 0, LONGEST) for mark in (". ", "! ", "? "))
        said, left_out = said[:cut + 1] if cut > 80 else said[:LONGEST].rsplit(" ", 1)[0] + ".", True
    return f"{said} The rest is on the screen.".strip() if left_out else said


class WindowsVoice:
    """The voices that are part of Windows, the same ones that pyttsx3 uses. Only for the thread that made it."""

    def __init__(self, settings, output=None):
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        self.voice = comtypes.client.CreateObject("SAPI.SpVoice")
        if output is not None:
            self.voice.AudioOutputStream = output
        chosen = self._choose(str(settings.get("speaker") or "").lower())
        if chosen is not None:
            self.voice.Voice = chosen
        self.voice.Rate = max(-10, min(10, int(settings.get("speaking_rate") or 0)))

    def _choose(self, name):
        voices = self.voice.GetVoices()
        voices = [voices.Item(i) for i in range(voices.Count)]
        by_name = [v for v in voices if name and name in v.GetDescription().lower()]
        # 4009 is English (India). 409 and 809 are English (US and UK). Answers are always in English.
        english = [v for language in ("4009", "409", "809") for v in voices if language in v.GetAttribute("Language").split(";")]
        return next(iter(by_name + english), None)

    def start(self, text):
        self.voice.Speak(text, NOW | INSTEAD | PLAIN)

    def finished(self, seconds):
        return bool(self.voice.WaitUntilDone(int(seconds * 1000)))

    def stop(self):
        self.voice.Speak("", NOW | INSTEAD)


class Speaker:
    """on is the owner's choice. While sounding() is true the microphone is not used, so that it never answers itself."""

    def __init__(self, settings, make_voice=WindowsVoice, tell=lambda text: None):
        self.settings, self.make_voice, self.tell = settings, make_voice, tell
        self.on = ON_WINDOWS or make_voice is not WindowsVoice
        self._change, self._text, self._turn = threading.Condition(), None, 0
        self._busy, self._quiet_from, self._thread = False, 0.0, None

    def say(self, text):
        """Returns at once. It takes the place of what is being said now."""
        text = spoken_form(text) if self.on else ""
        if not text:
            return
        with self._change:
            self._text, self._busy, self._turn = text, True, self._turn + 1  # busy from now on, before any sound
            if not self._thread or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, daemon=True)
                self._thread.start()
            self._change.notify()

    def stop(self):
        with self._change:
            self._text, self._turn = None, self._turn + 1
            self._change.notify()

    def sounding(self):
        return self._busy or time.monotonic() < self._quiet_from

    def _work(self):
        try:
            voice = self.make_voice(self.settings)
            while True:
                with self._change:
                    while self._text is None:
                        if self._busy:
                            self._quiet_from, self._busy = time.monotonic() + TAIL, False
                        self._change.wait()
                    text, turn, self._text = self._text, self._turn, None
                voice.start(text)
                end = time.monotonic() + MOST_SECONDS
                while not voice.finished(0.05):
                    if self._turn != turn or time.monotonic() > end:
                        voice.stop()
                        break
        except Exception as error:
            log.warning("speaking: not possible: %s: %s", type(error).__name__, str(error)[:200])
            self.on = False
            with self._change:
                self._text, self._busy = None, False
            self.tell("I can't speak aloud on this PC, so I only show my answers. Check that a speaker is connected, then turn the voice on again.")

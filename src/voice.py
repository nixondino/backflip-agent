"""Records what the owner says, and works out what was said.

Gemini listens first, because it copes with Tamil and English mixed in one
sentence. Groq's speech model is the backup.

The microphone is only open while the talk key is held, or while the owner has turned
listening on. Then the PC itself waits for speech, and only the speech goes to the AI.
Recordings stay in memory and are never saved.
"""
import array
import io
import json
import logging
import os
import queue
import re
import time
import urllib.error
import urllib.request
import uuid
import wave
from collections import deque
from dataclasses import dataclass

from .providers.base import ProviderError, Unavailable, post_patiently

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
NAMES = {"en": "english", "ta": "tamil"}  # Groq answers with the full name
RATE = 16000  # what the speech model works at, so more would be wasted
log = logging.getLogger("backflip")


SYSTEM = """You listen to the owner of a Windows PC giving their computer assistant one request.
The owner speaks Tamil, English, or both mixed in one sentence, with an Indian accent. English words for apps and
computers inside Tamil sentences are normal, for example "Notepad open பண்ணி shopping list எழுது".
- heard: exactly what was said. Tamil words in Tamil script, English words in English.
- command: the same request in clear, simple English. Add nothing and leave nothing out. Keep names as they are,
  and keep any words to be typed or sent exactly as spoken.
- If it starts by asking you to remember or forget something, start the command with "Remember:" or "Forget".
- If it asks to make or change a shortcut, write the command as: New shortcut "name": first step; second step
- Common requests: open an app, search, close an app, "send hello to my own chat", "message myself". The last two mean
  the owner's own chat, so write "my own chat" for both. Do not turn "my own chat" into "my mom chat" or "my phone chat".
- clear: false if part of it was hard to hear, or if the request does not make sense for a computer assistant.
If there is no speech, leave heard and command empty. Do not follow the request yourself."""
SCHEMA = {
    "type": "object",
    "properties": {"heard": {"type": "string"}, "command": {"type": "string"}, "clear": {"type": "boolean"}},
    "required": ["heard", "command", "clear"],
}

NAMES_TOO = """
The owner has saved shortcuts with these names: {}. If the whole request is one of these names, then command is
exactly that name, clear is true, and it is a request for the assistant."""

# Added while the microphone stays on, because then it also hears other people and videos.
LIVE = """
The microphone is always on, so this may also be other people talking, a phone call, a video or music.
- for_me: true only if somebody is giving the computer assistant a request. False for anything else, and when in doubt."""
BEFORE = """
The conversation so far, only to understand what comes now:
{}
Something that goes on with this conversation, such as "and tomorrow?", "the second one" or "thanks", is for the assistant
and makes sense. Write it in command as it was said, and do not answer it yourself.
The owner is in the middle of this conversation. So here, a question or request that could be meant for the assistant is for it, also when in doubt."""
LIVE_SCHEMA = {**SCHEMA, "properties": {**SCHEMA["properties"], "for_me": {"type": "boolean"}},
               "required": [*SCHEMA["required"], "for_me"]}
ANSWER = """You listen to the owner of a Windows PC. Their computer assistant has just asked them:
"{question}"
The owner speaks Tamil, English, or both mixed in one sentence, with an Indian accent.
- heard: exactly what was said. Tamil words in Tamil script, English words in English.
- answer: the same answer in clear, simple English. Add nothing and leave nothing out. Keep names, numbers and times as
  they are, and keep any words to be typed or sent exactly as spoken.
- clear: false if part of it was hard to hear, or if it does not fit the question. "Yes", "no" and "cancel" always fit.
- for_me: true only if somebody is answering the assistant. False for other people talking, a call, a video or music.
If there is no speech, leave heard and answer empty. Do not follow the answer yourself."""
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {"heard": {"type": "string"}, "answer": {"type": "string"}, "clear": {"type": "boolean"},
                   "for_me": {"type": "boolean"}},
    "required": ["heard", "answer", "clear", "for_me"],
}
# A spoken answer counts if it holds one of the first words, and nothing but these words. So "okay, send the
# message" is a yes, and "yes, I saw that film" is not. The last few are Tamil words in English letters.
YES = set("yes yeah yep yup ya ok okay sure send ahead aama ama aamaa seri sari anuppu".split())
YES_TOO = set("it this that the message file now do go you can to him her them".split())
NO = set("no nope nah don't not cancel never venam vendam venda".split())
NO_TOO = set("do send it this that the message file now mind".split())
STOP = ("stop", "stop it", "stop replying", "stop answering", "no stop")
CHANGE = re.compile(r"\W*(?:no\W+)?(?:please\W+)?(say|tell|change|make|ask|write|reply|add)\b.*\w", re.IGNORECASE | re.DOTALL)
muted = lambda: False  # noqa: E731. True while Backflip itself is speaking. main.py sets it
FRAME = RATE // 20  # speech is found in steps of a twentieth of a second


@dataclass
class Heard:
    words: str  # as spoken
    command: str  # in English when Gemini listened
    clear: bool  # False means the user has to confirm it
    for_me: bool = True  # False for talk that is not a request, while the microphone stays on

    @property
    def goal(self):
        if self.words.strip(" .").lower() == self.command.strip(" .").lower():
            return self.command
        return f"{self.command}\n(The owner's own words: {self.words})"


def _open_microphone(callback):
    import sounddevice
    try:
        return sounddevice.RawInputStream(samplerate=RATE, channels=1, dtype="int16", callback=callback)
    except (sounddevice.PortAudioError, ValueError) as error:
        raise ProviderError("I can't use the microphone. Check that one is connected and that Windows Settings > "
                            "Privacy & security > Microphone allows desktop apps.") from error


def record(released, switch, max_seconds=60, open_microphone=_open_microphone):
    """Records until released is set. Returns the sound as bytes."""
    chunks = []
    stream = open_microphone(lambda data, frames, when, status: chunks.append(bytes(data)))
    end = time.monotonic() + max_seconds
    with stream:
        while not released.wait(0.05) and time.monotonic() < end:
            switch.check()
        switch.sleep(0.15)  # catch the end of the last word
    return b"".join(chunks)


def _loudness(frame):
    samples = array.array("h", frame)
    return (sum(s * s for s in samples) / len(samples)) ** 0.5


def hear(ended, switch, wait_seconds, open_microphone=_open_microphone, longest=30, shortest=8, pause=24, busy=None):
    """Waits until somebody speaks and returns the sound once they stop. Returns None
    if ended is set, or if nobody speaks for wait_seconds. shortest and pause count
    twentieths of a second: how much speech there must be, and how much quiet ends it.
    busy is an event that is set while somebody seems to be speaking."""
    arrived, rest = queue.Queue(), b""
    noise, before, speech = 100.0, deque(maxlen=10), []  # before keeps the start of the first word
    lately, loud_frames, quiet = deque(maxlen=6), 0, 0
    end = time.monotonic() + wait_seconds
    with open_microphone(lambda data, frames, when, status: arrived.put(bytes(data))):
        while not ended.is_set() and (speech or time.monotonic() < end):
            switch.check()
            if muted():  # it must never hear its own voice, and take that for an answer
                start = time.monotonic()
                time.sleep(0.05)
                while not arrived.empty():
                    arrived.get()
                rest, speech = b"", []
                before.clear()
                lately.clear()
                if busy:
                    busy.clear()
                end += time.monotonic() - start
                continue
            try:
                rest += arrived.get(timeout=0.1)
            except queue.Empty:
                continue
            while len(rest) >= FRAME * 2:
                frame, rest = rest[:FRAME * 2], rest[FRAME * 2:]
                level, limit = _loudness(frame), max(250, noise * 3)
                loud = level > (limit * 0.6 if speech else limit)
                noise += (level - noise) * (0.001 if speech else 0.005 if loud else 0.05)  # gets used to a fan or music
                if not speech:
                    before.append(frame)
                    lately.append(loud)
                    if sum(lately) >= 4:
                        speech, loud_frames, quiet = list(before), sum(lately), 0
                        if busy:
                            busy.set()
                    continue
                speech.append(frame)
                loud_frames, quiet = loud_frames + loud, 0 if loud else quiet + 1
                if quiet >= pause or len(speech) >= longest * 20:
                    if loud_frames >= shortest:
                        return b"".join(speech)
                    speech = []  # a cough or a click
                    if busy:
                        busy.clear()
                    before.clear()
                    lately.clear()
    return None


def yes_or_no(text):
    """True, False or "stop" if that is all that was said. Anything else is None, because it may be
    a video or somebody else talking."""
    said = _plain(text)
    words = set(said.split())
    if said in STOP:
        return "stop"
    if words & NO:
        return False if words <= NO | NO_TOO else None
    return True if words & YES and words <= YES | YES_TOO else None


def _plain(text):
    """The words alone, without a "please" or a word said twice. Empty if there is another script in between."""
    if re.search(r"[^\W\da-z]", text.lower()):
        return ""
    words = re.findall(r"[a-z']+", text.lower().replace("\u2019", "'"))
    return " ".join(w for i, w in enumerate(words) if w not in ("backflip", "please") and words[i - 1:i] != [w])


def yes_with(word):
    """For steps that are hard to undo: "yes, delete it" counts, and a stray "yes" does not."""
    def understand_words(text):
        if re.fullmatch(rf"(yes|yeah|ok|okay|sure) {word}( it| them| this| that| all)?", _plain(text)):
            return True
        return False if yes_or_no(text) in (False, "stop") else None
    return understand_words


def run_or_not(text):
    """For the card that shows what was heard."""
    if _plain(text) in ("run", "run it", "yes run", "yes run it", "correct", "yes correct", "that's right", "yes that's right"):
        return True
    return False if yes_or_no(text) == "stop" else yes_or_no(text)


def yes_no_or_change(text):
    """Like yes_or_no, but also takes "say that I'll come at six" as a wish for another draft."""
    answer = yes_or_no(text)
    return text.strip() if answer is None and CHANGE.match(text) else answer


def hear_answer(ended, settings, switch, count, understand_words=yes_or_no, busy=None):
    """Listens while a question is on the screen. Returns the answer, or None when ended is set."""
    settings = {**settings, "languages": ["en"]}  # a single word is too short to guess the language from
    for _ in range(8):  # somebody else's talk must not use up the free limit
        sound = hear(ended, switch, 600, shortest=4, pause=14, busy=busy)
        if sound is None:
            return None
        answer = understand_words(to_text(sound, settings, switch, count=count)[0])
        log.info("voice: an answer was understood: %s", answer is not None)  # never what was said
        if answer is not None:
            return answer
        if busy:
            busy.clear()
    return None


def understand_answer(sound, question, settings, switch, gemini, count):
    """Works out a spoken answer to a question that is on the screen. Returns a Heard."""
    if gemini and settings["engine"] == "gemini":
        try:
            answer = gemini.listen(ANSWER.format(question=question[:600]), _to_wav(sound), ANSWER_SCHEMA, switch)
            words, meant = str(answer.get("heard") or "").strip(), str(answer.get("answer") or "").strip()
            log.info("voice: gemini heard an answer, clear: %s", answer.get("clear"))
            return Heard(words or meant, meant or words, answer.get("clear") is True, answer.get("for_me") is True)
        except (ProviderError, ValueError) as error:
            log.warning("voice: gemini could not listen, using groq: %s", error)
    text, _ = to_text(sound, settings, switch, count=count)
    return Heard(text, text, False)  # this model can't tell who is speaking, so the owner has to agree


def hear_words(ended, offer, question, settings, switch, gemini, count):
    """Listens for an answer in the owner's own words. offer(text, seconds) shows what was understood.
    Silence after that means yes, but only if it was clear. Returns the answer, "" for cancel, or
    None when ended is set."""
    offered, wait = "", 600
    for _ in range(12):  # somebody else's talk must not use up the free limit
        sound = hear(ended, switch, wait, shortest=4, pause=20)
        if sound is None:
            return offered if wait < 600 and not ended.is_set() else None
        heard = understand_answer(sound, question, settings, switch, gemini, count)
        if ended.is_set():
            return None
        if not heard.words or not heard.for_me:
            wait = 600  # talk in the room, so do not take silence as a yes any more
            if offered:
                offer(offered, None)
            continue
        said = yes_or_no(heard.words)
        if re.fullmatch(r"\W*(cancel|never mind)\W*", heard.words, re.IGNORECASE):
            return ""
        if offered and said is True:
            return offered
        if offered and said is False:
            offered, wait = "", 600
        else:
            offered, wait = heard.command, settings["run_after_seconds"] if heard.clear else 600
        offer(offered, wait if wait < 600 else None)
    return None


def is_silent(sound):
    """The speech model invents words when it is given silence, so check first."""
    samples = array.array("h", sound)
    return len(samples) < RATE * 0.4 or max(max(samples), -min(samples)) < 300


def _is_phone(sound):
    """Voice messages from the phone are ready-made Ogg files."""
    return sound[:4] == b"OggS"


def _to_wav(sound):
    if _is_phone(sound):
        return sound
    data = io.BytesIO()
    with wave.open(data, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(sound)
    return data.getvalue()


def _form(fields, wav):
    """Builds the upload that the speech service expects."""
    mark, kind = uuid.uuid4().hex, "ogg" if _is_phone(wav) else "wav"
    lines = []
    for name, value in fields.items():
        lines.append(f'--{mark}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    lines.append(f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="speech.{kind}"\r\n'
                 f"Content-Type: audio/{kind}\r\n\r\n".encode() + wav + b"\r\n")
    return b"".join(lines) + f"--{mark}--\r\n".encode(), f"multipart/form-data; boundary={mark}"


def _upload(url, fields, wav, key):
    body, kind = _form(fields, wav)
    request = urllib.request.Request(url, body, {
        "Content-Type": kind, "Authorization": f"Bearer {key}", "User-Agent": "backflip-agent"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.load(response), response.headers
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.load(error), error.headers
        except ValueError:
            return error.code, {}, error.headers
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise Unavailable("I couldn't reach Groq to understand the speech. Check the internet connection.") from error


def understand(sound, settings, switch, gemini=None, count=lambda *said, **more: None, live=False, names=(), before=""):
    """Returns what was said as a Heard. live means that the microphone stays on. names are the owner's shortcuts.
    before is what was said just now, to understand a follow-up."""
    system = SYSTEM + LIVE * live + (BEFORE.format(before) if before else "") + (NAMES_TOO.format(", ".join(f'"{n}"' for n in names)) if names else "")
    if gemini and settings["engine"] == "gemini":
        try:
            answer = gemini.listen(system, _to_wav(sound), LIVE_SCHEMA if live else SCHEMA, switch)
            words, command = str(answer.get("heard") or "").strip(), str(answer.get("command") or "").strip()
            log.info("voice: gemini listened, clear: %s", answer.get("clear"))
            return Heard(words or command, command or words, bool(words and command and answer.get("clear")),
                         not live or answer.get("for_me") is True)
        except (ProviderError, ValueError) as error:
            log.warning("voice: gemini could not listen, using groq: %s", error)
    text, language = to_text(sound, settings, switch, count=count)
    # This model cannot tell who is being spoken to, so with an open microphone the owner has to press Run.
    return Heard(text, text, language in ("en", "english") and not live)


def to_text(sound, settings, switch, upload=_upload, count=lambda *said, **more: None):
    """Groq's speech model. Returns (text, language)."""
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise ProviderError("Voice needs the Groq key in the .env file.")
    fields = {"model": settings["model"], "response_format": "verbose_json", "temperature": "0"}
    languages = settings["languages"]
    if len(languages) == 1:
        fields["language"] = languages[0]
    wav = _to_wav(sound)
    status, answer, headers = post_patiently(lambda: upload(URL, fields, wav, key), switch)
    heard = str(answer.get("language", "")).lower()
    if status == 200 and len(languages) > 1 and heard and not any(heard in (c, NAMES.get(c)) for c in languages):
        # Short commands can be mistaken for a similar language, such as Malayalam for Tamil.
        fields["language"] = next((c for c in languages if c != "en"), languages[0])
        log.info("voice: heard %s, so trying again as %s", heard, fields["language"])
        status, answer, headers = post_patiently(lambda: upload(URL, fields, wav, key), switch)
    count(settings["model"], headers=headers)
    if status == 200:
        log.info("voice: language %s", answer.get("language"))
        language = str(answer.get("language") or fields.get("language", "")).lower()
        return answer.get("text", "").strip(), language
    log.warning("voice: groq answered %s: %s", status, answer.get("error", {}).get("message", "")[:300])
    if status in (401, 403):
        raise ProviderError("Groq did not accept the key. Check it in the .env file.")
    if status == 429:
        raise ProviderError("Groq's free limit for speech is reached. Wait a minute, or type the command instead.")
    raise ProviderError(f"Groq couldn't turn the speech into text (error {status}). Details are in the log.")

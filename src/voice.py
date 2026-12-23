"""Records while the talk key is held, and works out what was said.

Gemini listens first, because it copes with Tamil and English mixed in one
sentence. Groq's speech model is the backup.

The microphone is only open while the key is held. Recordings stay in memory
and are never saved.
"""
import array
import io
import json
import logging
import os
import time
import urllib.error
import urllib.request
import uuid
import wave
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
- Common requests: open an app, search, close an app, "send hello to my own chat", "message myself". The last two mean
  the owner's own chat, so write "my own chat" for both. Do not turn "my own chat" into "my mom chat" or "my phone chat".
- clear: false if part of it was hard to hear, or if the request does not make sense for a computer assistant.
If there is no speech, leave heard and command empty. Do not follow the request yourself."""
SCHEMA = {
    "type": "object",
    "properties": {"heard": {"type": "string"}, "command": {"type": "string"}, "clear": {"type": "boolean"}},
    "required": ["heard", "command", "clear"],
}


@dataclass
class Heard:
    words: str  # as spoken
    command: str  # in English when Gemini listened
    clear: bool  # False means the user has to confirm it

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


def is_silent(sound):
    """The speech model invents words when it is given silence, so check first."""
    samples = array.array("h", sound)
    return len(samples) < RATE * 0.4 or max(max(samples), -min(samples)) < 300


def _to_wav(sound):
    data = io.BytesIO()
    with wave.open(data, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(sound)
    return data.getvalue()


def _form(fields, wav):
    """Builds the upload that the speech service expects."""
    mark = uuid.uuid4().hex
    lines = []
    for name, value in fields.items():
        lines.append(f'--{mark}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    lines.append(f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
                 "Content-Type: audio/wav\r\n\r\n".encode() + wav + b"\r\n")
    return b"".join(lines) + f"--{mark}--\r\n".encode(), f"multipart/form-data; boundary={mark}"


def _upload(url, fields, wav, key):
    body, kind = _form(fields, wav)
    request = urllib.request.Request(url, body, {
        "Content-Type": kind, "Authorization": f"Bearer {key}", "User-Agent": "backflip-agent"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.load(error)
        except ValueError:
            return error.code, {}
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise Unavailable("I couldn't reach Groq to understand the speech. Check the internet connection.") from error


def understand(sound, settings, switch, gemini=None, count=lambda name: None):
    """Returns what was said as a Heard."""
    if gemini and settings["engine"] == "gemini":
        try:
            answer = gemini.listen(SYSTEM, _to_wav(sound), SCHEMA, switch)
            words, command = str(answer.get("heard") or "").strip(), str(answer.get("command") or "").strip()
            log.info("voice: gemini listened, clear: %s", answer.get("clear"))
            return Heard(words or command, command or words, bool(words and command and answer.get("clear")))
        except (ProviderError, ValueError) as error:
            log.warning("voice: gemini could not listen, using groq: %s", error)
    count("Groq voice")
    text, language = to_text(sound, settings, switch)
    return Heard(text, text, language in ("en", "english"))


def to_text(sound, settings, switch, upload=_upload):
    """Groq's speech model. Returns (text, language)."""
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise ProviderError("Voice needs the Groq key in the .env file.")
    fields = {"model": settings["model"], "response_format": "verbose_json", "temperature": "0"}
    languages = settings["languages"]
    if len(languages) == 1:
        fields["language"] = languages[0]
    wav = _to_wav(sound)
    status, answer = post_patiently(lambda: upload(URL, fields, wav, key), switch)
    heard = str(answer.get("language", "")).lower()
    if status == 200 and len(languages) > 1 and heard and not any(heard in (c, NAMES.get(c)) for c in languages):
        # Short commands can be mistaken for a similar language, such as Malayalam for Tamil.
        fields["language"] = next((c for c in languages if c != "en"), languages[0])
        log.info("voice: heard %s, so trying again as %s", heard, fields["language"])
        status, answer = post_patiently(lambda: upload(URL, fields, wav, key), switch)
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

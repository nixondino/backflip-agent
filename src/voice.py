"""Records while the talk key is held, and turns the speech into text with Groq.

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

from .providers.base import ProviderError, Unavailable, post_patiently

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
NAMES = {"en": "english", "ta": "tamil"}  # Groq answers with the full name
RATE = 16000  # what the speech model works at, so more would be wasted
log = logging.getLogger("backflip")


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


def to_text(sound, settings, switch, upload=_upload):
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise ProviderError("Voice needs the Groq key in the .env file.")
    fields = {"model": settings["model"], "response_format": "verbose_json", "temperature": "0",
              "prompt": settings["hint"]}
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
        return answer.get("text", "").strip()
    log.warning("voice: groq answered %s: %s", status, answer.get("error", {}).get("message", "")[:300])
    if status in (401, 403):
        raise ProviderError("Groq did not accept the key. Check it in the .env file.")
    if status == 429:
        raise ProviderError("Groq's free limit for speech is reached. Wait a minute, or type the command instead.")
    raise ProviderError(f"Groq couldn't turn the speech into text (error {status}). Details are in the log.")

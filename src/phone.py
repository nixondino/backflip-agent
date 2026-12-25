"""Lets the owner use Backflip from their phone, through their own Telegram bot.

The PC asks Telegram for new messages, so nothing on the PC is open to the internet.
Only the one Telegram account that typed the code from this PC's screen is listened to.
Every question that Backflip asks on the PC is asked on the phone too, with the same rules.
"""
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request

from .config import ROOT

log = logging.getLogger("backflip")
API = "https://api.telegram.org/"
TOKEN = re.compile(r"\d{5,}:[\w-]{30,}")
OLD = 120  # seconds. A message from while the PC was off must not start anything later
CODE_MINUTES, WRONG_CODES = 10, 5


class PhoneError(Exception):
    """Something the owner should be told. Never contains the token."""


def save_token(token, path=ROOT / ".env"):
    """Puts the bot's token in .env and leaves the other lines as they are."""
    if not TOKEN.fullmatch(token):
        raise PhoneError("That does not look like a bot token. It has numbers, a colon, and then a long row of letters.")
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    lines = [line for line in lines if not line.startswith("TELEGRAM_BOT_TOKEN=")]
    path.write_text("\n".join([*lines, f"TELEGRAM_BOT_TOKEN={token}"]) + "\n", encoding="utf-8")
    os.environ["TELEGRAM_BOT_TOKEN"] = token


class Telegram:
    """The few web requests that are needed. The token is part of the address, so addresses are never logged."""

    def __init__(self, token):
        self._token = token

    def _open(self, address, body, timeout):
        request = urllib.request.Request(address, body, {"Content-Type": "application/json", "User-Agent": "backflip-agent"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code in (401, 404):
                raise PhoneError("Telegram did not accept the bot token. Press Phone to enter it again.") from None
            raise ConnectionError(f"Telegram answered {error.code}") from None
        except (OSError, ValueError) as error:
            raise ConnectionError(f"Telegram could not be reached: {type(error).__name__}") from None

    def call(self, method, within=20, **fields):
        answer = self._open(f"{API}bot{self._token}/{method}", json.dumps(fields).encode(), within)
        return json.loads(answer).get("result")

    def download(self, file_id):
        path = self.call("getFile", file_id=file_id)["file_path"]
        return self._open(f"{API}file/bot{self._token}/{path}", None, 30)


class Question:
    def __init__(self, understand):
        self.id, self.understand = secrets.token_hex(4), understand  # understand(text) gives the answer or None
        self.choices = []
        self.answer, self.answered, self.message = None, threading.Event(), None


class Phone:
    """on_text(text) runs a command, on_voice(sound) a spoken one, on_stop() stops everything.
    to_words(sound) turns a voice message into text, for answers. tell(text) shows something on the PC."""

    def __init__(self, on_text, on_voice, on_stop, to_words, tell, path=ROOT / "logs" / "phone.json",
                 connect=Telegram, now=time.time):
        self.on_text, self.on_voice, self.on_stop, self.to_words, self.tell = on_text, on_voice, on_stop, to_words, tell
        self.path, self._connect, self.now = path, connect, now
        self.telegram = self.name = self.question = self.code = None
        self.code_until = self.wrong = 0
        self._stop = threading.Event()
        try:
            self.owner = int(json.loads(path.read_text(encoding="utf-8"))["owner"])
        except (OSError, ValueError, KeyError, TypeError):
            self.owner = None

    @property
    def on(self):
        return bool(self.telegram and self.owner)

    def start(self, token):
        """Begins listening to the bot. Raises PhoneError or ConnectionError."""
        self.stop()
        telegram = self._connect(token)
        self.name = telegram.call("getMe")["username"]
        self.telegram, self._stop = telegram, threading.Event()
        threading.Thread(target=self._listen, args=(telegram, self._stop), daemon=True).start()

    def stop(self):
        self._stop.set()
        self.telegram = None

    def new_code(self):
        """A code for the owner to send from the phone. It works once, for a few minutes."""
        self.code, self.wrong = f"{secrets.randbelow(10 ** 6):06}", 0
        self.code_until = self.now() + CODE_MINUTES * 60
        return self.code

    def forget(self):
        """Disconnects the phone."""
        self.stop()
        self.owner = self.code = None
        self.path.unlink(missing_ok=True)

    # ---- to the phone ----
    def send(self, text, **more):
        """Sends without ever failing. Returns the message's number, or None."""
        telegram, owner, sent = self.telegram, self.owner, None
        if not telegram or not owner:
            return None
        for part in [text[i:i + 4000] for i in range(0, len(text), 4000)][:5]:
            try:
                sent = telegram.call("sendMessage", chat_id=owner, text=part, **more)
            except (ConnectionError, PhoneError) as error:
                log.warning("phone: could not send: %s", error)
                return None
        return sent and sent.get("message_id")

    def ask(self, text, ended, understand, choices=()):
        """Asks on the phone. Returns the answer, or None once ended is set. choices are (label, answer)."""
        question = self.question = Question(understand)
        question.choices = [answer for _, answer in choices]
        buttons = [[{"text": label, "callback_data": f"{question.id}:{i}"} for i, (label, _) in enumerate(choices)]]
        question.message = self.send(text, **({"reply_markup": {"inline_keyboard": buttons}} if choices else {}))
        while not question.answered.wait(0.1) and not ended.is_set():
            pass
        if self.question is question:
            self.question = None
        if choices and question.message:
            self._quietly("editMessageReplyMarkup", chat_id=self.owner, message_id=question.message)  # removes the buttons
        if not question.answered.is_set():
            self.send("That question is closed now.")
        return question.answer

    def _quietly(self, method, **fields):
        try:
            if self.telegram:
                self.telegram.call(method, **fields)
        except (ConnectionError, PhoneError) as error:
            log.warning("phone: %s", error)

    # ---- from the phone ----
    def _listen(self, telegram, stop):
        after, wait = None, 5
        while not stop.is_set():
            try:
                # The first time, only look at the newest message from before now.
                place = {"offset": -1, "timeout": 0} if after is None else {"offset": after, "timeout": 50}
                updates = telegram.call("getUpdates", within=70, allowed_updates=["message", "callback_query"], **place) or []
                wait = 5
            except PhoneError as error:
                self.telegram = None
                self.tell(str(error))
                return
            except (ConnectionError, ValueError) as error:
                log.info("phone: %s", error)
                stop.wait(wait)
                wait = min(wait * 2, 60)
                continue
            first = after is None
            after = max([after or 0, *(u["update_id"] + 1 for u in updates)])
            for update in updates:
                if stop.is_set():
                    break
                try:
                    self.handle(update, late=first)
                except Exception:
                    log.exception("phone: could not handle a message")

    def handle(self, update, late=False):
        """late means that it was sent before Backflip was opened."""
        press = update.get("callback_query")
        if press:
            if press["from"]["id"] == self.owner:
                self._quietly("answerCallbackQuery", callback_query_id=press["id"])
                self._pressed(str(press.get("data") or ""))
            return
        message = update.get("message") or {}
        chat, sender = message.get("chat") or {}, message.get("from") or {}
        if chat.get("type") != "private" or sender.get("id") != chat.get("id") or sender.get("is_bot"):
            return
        text = str(message.get("text") or "").strip()
        if self.owner is None:
            self._pair(sender["id"], text)
            return
        if sender["id"] != self.owner:
            log.warning("phone: ignored somebody else")
            return
        command = text.lower().lstrip("/").rstrip(".! ")
        if command == "stop":
            self.send("OK, stopping.")
            self.on_stop()
        elif late or self.now() - message.get("date", 0) > OLD:
            self.send("I got this too late, so I did not do it. Send it again if you still want it.")
        elif command in ("start", "help"):
            self.send("Send me what you want done on your PC, as text or as a voice message. I ask here before I send or "
                      "delete anything. Send /shortcuts to see your shortcuts, and /stop to stop me.")
        elif message.get("voice"):
            if message["voice"].get("duration", 0) > 60:
                self.send("That is too long. Please keep it under a minute.")
            else:  # in its own thread, so that /stop still works
                threading.Thread(target=self._spoken, args=(message["voice"]["file_id"], self.question), daemon=True).start()
        elif text and self.question:
            self._answer(self.question, text)
        elif text:
            self.on_text(text)
        else:
            self.send("I can only read text and voice messages.")

    def _pair(self, sender, text):
        if not self.code or self.now() > self.code_until:
            return
        if secrets.compare_digest(text.encode(), self.code.encode()):
            self.owner, self.code = sender, None
            self.path.parent.mkdir(exist_ok=True)
            self.path.write_text(json.dumps({"owner": sender}), encoding="utf-8")
            log.info("phone: connected")
            self.tell("Your phone is connected. Only your Telegram account can use Backflip.")
            self.send("Connected. Send me what you want done on your PC, as text or as a voice message. Send /stop to stop me.")
        elif not text.startswith("/"):
            self.wrong += 1
            if self.wrong >= WRONG_CODES:
                self.code = None
                self.tell("Somebody sent a wrong code five times, so that code no longer works. Press Phone for a new one.")

    def _pressed(self, data):
        question, (number, _, choice) = self.question, data.partition(":")
        if question and number == question.id and choice.isdigit() and int(choice) < len(question.choices):
            self._finish(question, question.choices[int(choice)])

    def _answer(self, question, text):
        answer = question.understand(text)
        if answer is None:
            self.send("Sorry, I need a clear answer. You can press a button above.")
        else:
            self._finish(question, answer)

    @staticmethod
    def _finish(question, answer):
        if not question.answered.is_set():
            question.answer = answer
            question.answered.set()

    def _spoken(self, file_id, question):
        try:
            sound = self.telegram.download(file_id)
            if not question:
                self.on_voice(sound)
                return
            words = self.to_words(sound)
            if words and question is self.question:
                self.send(f"I heard: {words}")
                self._answer(question, words)
        except Exception as error:
            log.warning("phone: voice message: %s", type(error).__name__)
            self.send("I couldn't understand that voice message. Please type it instead.")

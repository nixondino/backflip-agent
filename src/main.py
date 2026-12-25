"""Starts the app and joins the parts together."""
import os
import re
import sys
import threading
import time

from . import files, voice
from .apps import start_menu
from .core.planner import AGENTS, Planner, may_be_talk, may_need_a_plan, own_words, refers_back
from .browser.browser import Browser
from .config import ROOT, keys_present, load_config, setup_logging
from .database.database import PREFERENCES, History
from .hotkey import listen, listen_while_held
from .lessons import Lessons
from .memory import Memory
from .phone import Phone, PhoneError, save_token
from .providers import ProviderError, make_provider
from .research import Researcher
from .safety import MOVED, Blocklist, Stopped, StopSwitch
from .shortcuts import Shortcuts
from .speaking import Speaker
from .ui import make_app
from .ui.questions import COMPLETED, EXECUTING, IDLE, PLANNING
from .usage import Usage
from .windows import ON_WINDOWS, active_window, already_open, go_to_last_used, set_app_id, set_dpi_aware

# What the history keeps of each step. The AI's own words can quote the screen, so they are only shown live.
STEP_NAMES = {
    "click": "Clicked", "double_click": "Double-clicked", "right_click": "Right-clicked", "type_text": "Typed text",
    "press_keys": "Pressed keys", "scroll": "Scrolled", "open_app": "Opened an app", "close_app": "Closed an app",
    "wait": "Waited", "ask_user": "Asked you something", "open_chat": "Opened a chat", "send_message": "Wrote a message",
    "delete_message": "Deleted a message", "reply_for_me": "Answered messages", "find_file": "Looked for a file",
    "attach_file": "Attached a file", "send_file": "Sent a file", "make_folder": "Made a folder", "rename": "Renamed something",
    "move": "Moved something", "open_file": "Opened a file", "write_file": "Wrote a file", "delete": "Deleted something", "open_website": "Opened a website",
    "search": "Searched", "volume": "Changed the volume", "look_up": "Looked something up", "study": "Studied something",
    "search_web": "Searched the web", "open_page": "Opened a page", "fill": "Filled in a box", "choose": "Chose from a list",
    "press_enter": "Pressed Enter", "go_back": "Went back", "read_more": "Read on", "collect": "Collected facts",
    "save_table": "Saved the table", "list_folder": "Looked in a folder", "search_documents": "Searched in documents",
    "read_document": "Read a document", "organise": "Sorted a folder", "undo_organise": "Undid the sorting", "make_excel": "Made an Excel file",
    "tidy_table": "Tidied a table", "add_rows": "Added rows", "write_report": "Wrote a report", "note": "Noted a fact",
    "draw": "Drew on the screen",
}
SPEAK = "speak"  # the name of the setting in the history file
STOP_LISTENING = re.compile(r"\W*(?:please\W+)?(?:stop|quit|end|turn off)\W+(?:the\W+)?listening\b", re.IGNORECASE)

PROBABLY_FOR_ME = 45  # seconds after an answer, or after Listen is pressed, in which talk is probably meant for Backflip


class Backflip:
    def __init__(self, window=None):
        set_dpi_aware()
        self.log = setup_logging()
        self.config = load_config()
        self.switch = StopSwitch()
        self.blocklist = Blocklist(self.config)
        self.worker = None
        self.usage = Usage(self.config)
        self.provider = None  # made on the first command, then kept
        self.browser = Browser(self.config["blocked"]["title_words"], search=self.config["browser"]["search"])
        self.memory, self.lessons, self.shortcuts = Memory(), Lessons(), Shortcuts()
        self.studies = set()  # the stop switches of searches running in the background
        self.history = History()
        self.speaker = Speaker(self.config["voice"], tell=self._cannot_speak)
        self.speaker.on = self.speaker.on and self.history.preferences().get(SPEAK) != "off"
        voice.muted = self.speaker.sounding
        self.chat = None  # where the task that runs now was asked. None is a chat that has no messages yet
        self.app = make_app(window or self.config.get("window", "new"), self.log, on_command=self.on_command, on_stop=self.stop,
                            on_test=self.on_test, confirm_timeout=self.config["confirm"]["timeout_seconds"],
                            on_live=self.on_live, on_speak=self.on_speak, on_phone=self.on_phone, on_pause=self.on_pause, history=self.history)
        self.app.set_speaking(self.speaker.on)
        self.hotkey = listen(self.config["hotkeys"]["stop"], self.stop)
        self.talk_key = listen_while_held(self.config["hotkeys"]["talk"],
                                          lambda: self.on_talk(True), lambda: self.on_talk(False))
        self.let_go = threading.Event()  # set when the talk key is released
        self.ignored = []  # when it heard talk that seemed not meant for it
        self.follow_up_until = 0  # just after an answer, what is said is probably meant for Backflip
        self.live = self.waiting = False  # listening is on, and it is waiting for somebody to speak
        self.typed, self.end_wait = None, threading.Event()  # typed is what to do instead of listening
        self.from_phone = self.typed_on_phone = False  # the task that runs now came from the phone
        self.connecting = None
        self.phone = Phone(self.on_phone_text, self.on_phone_voice, self.stop, self._phone_words, self._phone_says)

    def stop(self):
        # The switch goes first, so stopping never waits for the window.
        self.switch.stop()
        self.speaker.stop()
        for switch in list(self.studies):
            switch.stop()
        self.app.cancel_confirm()

    def on_speak(self):
        """The Voice button turns spoken answers on or off."""
        self.speaker.stop()
        self.speaker.on = not self.speaker.on
        self.history.save_preferences({SPEAK: "" if self.speaker.on else "off"})
        self.app.set_speaking(self.speaker.on)
        self.speaker.say("I will say my answers aloud.")

    def _cannot_speak(self, text):
        self.app.say(text)
        self.app.set_speaking(False)

    def on_pause(self):
        """The Pause button. The task waits before its next step, until it is pressed again."""
        if not self.switch.is_paused:
            self.switch.pause()
            if self.switch.is_paused:
                self.app.set_pausing(True)
            return

        def go_on():
            if self._our_window_is_active():  # the task needs the window it was working in
                self.app.minimise()
                time.sleep(0.5)
                if self._our_window_is_active():
                    go_to_last_used()
            self.app.set_pausing(False)
            self.switch.resume()

        threading.Thread(target=go_on, daemon=True).start()

    @staticmethod
    def _our_window_is_active():
        window = active_window()
        return bool(window) and window.pid == os.getpid()

    def _asked(self, text, who="you"):
        """Shows what the user asked, in the chat that is open in the window."""
        self.chat = self.app.open_chat(text)
        self._tell(text, who)

    def _tell(self, text, who="backflip", chat=None):
        """Says something that belongs in the chat, and keeps it there."""
        chat = chat or self.chat
        if chat:
            self.history.add_message(chat, who, text)
        self.app.say(text, who, chat)

    def start_task(self, label, func, spoken=False, phone=False, aloud=False):
        """Runs func in the background. For spoken tasks, the result also appears on the screen.
        aloud also says it. phone means that the owner is not at the PC, so questions and results go to the phone too."""
        def tell(text, aloud=aloud):
            text = text.removeprefix("Backflip: ")
            self._tell(text)
            if spoken:
                self.app.show_reply(text)
            if aloud and not phone:
                self.speaker.say(text)
            if phone:
                self.phone.send(text)

        if self.worker and self.worker.is_alive():
            self.app.say("Still busy. Press Ctrl+Alt+Q to stop the current task.")
            if phone:
                self.phone.send("I'm still busy with something else. Send /stop to stop that first.")
            return
        self.switch.reset()

        def work():
            self.log.info("start: %s%s", label, ", from the phone" if phone else "")
            self.from_phone = phone
            self.app.set_active(f"{label}  ·  Ctrl+Alt+Q stops")
            try:
                tell(func() or f"{label}: finished.")
                self.log.info("finished: %s", label)
            except Stopped:
                tell(f"Stopped, because {self.switch.reason}.", False)
                self.log.info("stopped: %s, because %s", label, self.switch.reason)
            except ProviderError as error:
                tell(str(error))
                self.log.warning("provider: %s", error)
            except Exception:
                tell(f"{label}: something went wrong. Details are in logs/backflip.log.")
                self.log.exception("failed: %s", label)
            finally:
                self.from_phone = False
                self.app.set_active(None)

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def on_command(self, text):
        if self.waiting:  # the listening task runs it, and then goes on listening
            self._asked(text)
            self.speaker.stop()
            self.typed, self.typed_on_phone = lambda: self._work_on(text), False
            self.end_wait.set()
            return
        if not self._busy():
            self._asked(text)
        self.start_task("Working", lambda: self._work_on(text), aloud=True)

    def _busy(self):
        return bool(self.worker and self.worker.is_alive())

    # ---- the phone ----
    def _start_from_phone(self, func):
        if self.waiting:
            self.typed, self.typed_on_phone = func, True
            self.end_wait.set()
        else:
            self.start_task("Working for your phone", func, phone=True)

    def _phone_says(self, text):
        self.app.say(text)
        self.app.set_phone(self.phone.on)

    def on_phone_text(self, text):
        if self.waiting or not self._busy():
            self._asked(text, "phone")
        self._start_from_phone(lambda: self._work_on(text))

    def on_phone_voice(self, sound):
        def work():
            heard = voice.understand(sound, self.config["voice"], self.switch, self._gemini(), self.usage.count,
                                     names=self.shortcuts.names())
            if not heard.words:
                return "I couldn't make out any words. Please try again."
            self._asked(heard.command, "phone")
            if heard.clear:
                self.phone.send(f"I heard: {heard.command}")
            elif not self.ask_aloud(f"I'm not sure I understood. Is this right?\n\n{heard.command}"):
                return "OK, I won't do that."
            return self._work_on(heard.goal)

        self._start_from_phone(work)

    def _phone_words(self, sound):
        """What was said in a voice message that answers a question."""
        return voice.understand_answer(sound, "a question about what you are doing now", self.config["voice"], self.switch,
                                       self._gemini(), self.usage.count).command

    def _gemini(self):
        """The provider that can listen, or None."""
        if not self.provider:
            keys_present()  # reads .env again, in case a key was just added
            self.provider = make_provider(self.config, self.usage.count, self.app.say)
        return next((p for p in self.provider.providers if hasattr(p, "listen")), None)

    def on_phone(self):
        """The Phone button connects a phone, or disconnects it."""
        if self.worker and self.worker.is_alive():  # its questions use the same pop-up
            self.app.say("Still busy. Press Phone again when this is finished.")
        elif not (self.connecting and self.connecting.is_alive()):
            self.connecting = threading.Thread(target=self._connect_phone, daemon=True)
            self.connecting.start()

    def _connect_phone(self):
        if self.phone.on:
            if self.app.ask("Your phone can control Backflip now.\n\nDisconnect it?"):
                self.phone.forget()
                self.app.set_phone(False)
                self.app.say("The phone is disconnected.")
            return
        keys_present()
        token, problem = os.getenv("TELEGRAM_BOT_TOKEN", "").strip(), ""
        for _ in range(3):
            try:
                if not token:
                    token = (self.app.ask_text(f"{problem}Paste the token of your Telegram bot here. @BotFather in Telegram "
                                               "gives it to you. It is saved in .env on this PC only.", secret=True) or "").strip()
                    if not token:
                        return
                    save_token(token)
                if not self.phone.telegram:
                    self.phone.start(token)
                break
            except PhoneError as error:
                token, problem = "", f"{error}\n\n"
            except ConnectionError as error:
                self.app.say(f"{error}. Check the internet connection, then press Phone again.")
                return
        else:
            return
        if self.phone.on:
            self.app.set_phone(True)
            self.app.say("Your phone is connected.")
            return
        text = (f"On your phone, open t.me/{self.phone.name} in Telegram, press Start, and send this code: "
                f"{self.phone.new_code()}")
        self.app.say(f"{text}\nIt works for 10 minutes. Do not share it.")
        self.app.show_reply(text, "Connect your phone")

    def _resume_phone(self):
        """When Backflip opens, a phone that was connected before works again."""
        token, wait = os.getenv("TELEGRAM_BOT_TOKEN", "").strip(), 10
        while token and self.phone.owner and not self.phone.on:
            try:
                self.phone.start(token)
                self.app.set_phone(True)
            except PhoneError as error:
                self.app.say(str(error))
                return
            except ConnectionError:  # the internet may not be there yet
                time.sleep(wait)
                wait = min(wait * 2, 300)

    def on_talk(self, down):
        """The talk key went down or up. Must return at once."""
        if not down:
            self.let_go.set()
            return
        self.speaker.stop()  # the owner wants to say something
        if not (self.worker and self.worker.is_alive()):
            self.let_go.clear()
            self.chat = None  # until it is known what was said
            self.start_task("Listening", self._listen, spoken=True, aloud=True)

    def _listen(self):
        self.app.set_active("Listening  ·  let go when you have finished")
        sound = voice.record(self.let_go, self.switch)
        if voice.is_silent(sound):
            return "I didn't hear anything. Hold the keys down while you speak."
        return self._run_spoken(sound)

    def on_live(self):
        """The Listen button turns listening on or off."""
        if self.live:
            self.live = False
            self.speaker.stop()
            self.end_wait.set()
            self.app.set_live(False)
        elif self.worker and self.worker.is_alive():
            self.app.say("Still busy. Press Listen again when this is finished.")
        else:
            self.live, self.chat = True, None
            self.app.set_live(True)
            self.start_task("Listening", self._listen_live)

    def _listen_live(self):
        """Hears one command after another until it is turned off."""
        limit, failed, answered = self.config["voice"]["live_minutes"] * 60, 0, False
        end = time.monotonic() + limit
        self.follow_up_until, self.ignored = time.monotonic() + PROBABLY_FOR_ME, []
        self.app.say("I'm listening. Just speak, and stop for a moment when you have finished. You can also ask me something, and go on from my answer.")
        try:
            while self.live:
                self.typed = None
                self.end_wait.clear()
                self.waiting = True
                if self.speaker.sounding():
                    self.app.set_active("Speaking  ·  Ctrl+Alt+Space skips it")
                    while self.speaker.sounding() and not self.end_wait.is_set():
                        self.switch.sleep(0.05)
                if answered:
                    self.follow_up_until, answered = time.monotonic() + PROBABLY_FOR_ME, False
                self.app.set_active("Listening  ·  just speak. Ctrl+Alt+Q turns this off")
                if not self.live:  # it was turned off just now
                    break
                sound = voice.hear(self.end_wait, self.switch, end - time.monotonic())
                self.waiting = False
                if self.typed is None and sound is None:
                    if self.live:
                        return f"I stopped listening, because I heard no command for {limit / 60:g} minutes."
                    break
                try:
                    self.from_phone = self.typed is not None and self.typed_on_phone
                    reply = self._run_spoken(sound, live=True) if self.typed is None else self.typed()
                    failed = 0
                except Stopped:
                    if self.switch.reason != MOVED:
                        raise
                    self.switch.reset()
                    reply = f"Stopped, because {MOVED}. I'm still listening."
                except ProviderError as error:
                    failed += 1
                    if failed == 3:
                        raise
                    reply = str(error)
                if reply:
                    answered = True
                    reply = reply.removeprefix("Backflip: ")
                    self._tell(reply)
                    self.app.show_reply(reply)
                    if self.from_phone:
                        self.phone.send(reply)
                    else:
                        self.speaker.say(reply)
                    end = time.monotonic() + limit
            return "I stopped listening."
        finally:
            self.live = self.waiting = False
            self.app.set_live(False)

    def _run_spoken(self, sound, live=False):
        """Works out what was said, shows it, and does it. Returns None for talk that was not for Backflip."""
        self.app.set_active("Working out what you said")
        gemini = self._gemini()
        heard = voice.understand(sound, self.config["voice"], self.switch, gemini, self.usage.count, live,
                                 names=self.shortcuts.names(), before=self._said_before() if live else "")
        self.app.set_note(self.usage.text())
        title = None
        if live and heard.words and not heard.for_me:
            now = time.monotonic()
            self.ignored = [at for at in self.ignored if now - at < 60] + [now]
        if live and heard.words and not heard.for_me and len(heard.words.split()) <= 25 and (now < self.follow_up_until or len(self.ignored) >= 2):
            # Just after an answer or after pressing Listen it is probably for Backflip, and so is something that is
            # said again. So ask instead of ignoring it, but only once each time.
            self.log.info("voice: maybe for me, so I ask")
            self.ignored = []
            heard.clear, heard.for_me, title = False, True, "Was that for me?"
            self.follow_up_until = 0
        if live and not (heard.words and heard.for_me):
            self.log.info("voice: talk that was not for me")  # never what was said
            return None
        if live and STOP_LISTENING.match(heard.command):
            self.log.info("voice: the owner said to stop listening")
            self.live = False
            return None
        if not heard.words:
            return "I couldn't make out any words. Please try again."
        if not title:
            self._asked(heard.words)
        self.app.set_active("Check what I heard  ·  Ctrl+Alt+Q cancels")
        seconds = self.config["voice"]["conversation_seconds" if live else "run_after_seconds"]
        choice = self.app.show_heard(heard, seconds, self.switch,
                                     unsure_seconds=15 if live else 60, title=title,
                                     listen=lambda ended, busy: self._hear_answer(ended, voice.run_or_not, busy))
        if title and choice == "cancel":
            return None
        if title:
            self._asked(heard.words)
        if choice != "run":
            return "OK, I won't run that." if choice == "cancel" else "Change the words, then press Enter."
        return self._work_on(heard.goal)

    def _said_before(self, most=5, minutes=10):
        """The last things that were said in this chat, for the one who has to understand a follow-up."""
        said = [m for m in self.history.messages(self.chat, most) if time.time() - m["at"] < minutes * 60] if self.chat else []
        return "\n".join(f"{'Assistant' if m['who'] == 'backflip' else 'Owner'}: {m['text'][:300]}" for m in said)

    # ---- what the agent can use besides the mouse and keyboard ----
    def recall(self, goal):
        return self.memory.recall(goal)

    def taught(self, goal):
        return [*self._about_owner(), *self.lessons.recall(goal)]

    def _about_owner(self):
        """The preferences and the most used apps, as sentences for the AI."""
        saved, apps = self.history.preferences(), self.history.top_apps()
        lines = [sentence.format(saved[name]) for name, (_, sentence) in PREFERENCES.items() if saved.get(name)]
        return lines + ([f"The apps the owner uses most: {', '.join(row['name'] for row in apps)}."] if apps else [])

    def find_file(self, name):
        return files.find(name, self.config["files"]["folders"])

    def _hear_answer(self, ended, understand_words, busy=None, hint='say "yes" or "no"'):
        """Listens for a short answer while a pop-up is open. Clicking always works too."""

        def understand(text):
            answer = understand_words(text)
            if answer is None and text.strip() and not ended.is_set():  # shown, never written down
                self.app.set_active(f'I heard "{text.strip()[:40]}". Please {hint}')
            return answer

        try:
            return voice.hear_answer(ended, self.config["voice"], self.switch, self.usage.count, understand, busy)
        except Stopped:
            pass
        except ProviderError as error:
            self.app.say(f"I can't hear your answer, so please click. {error}")
        except Exception:
            self.log.exception("failed: hearing the answer")

    def ask_carefully(self, question):
        """Asks before a step that may be hard to undo. A plain "yes" could be somebody else or a
        video, so the spoken answer also has to say what is being approved."""
        first = question.split("\n")[0].lower()
        word = "delete" if "recycle bin" in first or "delete" in first else "close" if "to close" in first else "do"
        hint = f'say "yes, {word} it" or "no"'
        if self.from_phone:
            return self._ask_phone(question, voice.yes_with(word), [(f"Yes, {word} it", True), ("No", False)]) is True
        self.speaker.say(question)
        answer = self.app.ask(f"{question}\n\nI'm listening: {hint}.",
                              lambda ended: self._hear_answer(ended, voice.yes_with(word), hint=hint))
        self.speaker.stop()
        self.app.set_note(self.usage.text())
        return answer is True

    def _ask_phone(self, question, understand, choices):
        """Asks on the phone and on the PC. The first answer counts, and the PC's microphone stays off."""
        return self.app.ask(f"{question}\n\nI asked this on your phone too.",
                            lambda ended: self.phone.ask(question, ended, understand, choices),
                            self.config["phone"]["answer_seconds"])

    def ask_aloud(self, question, change=False):
        """Asks before sending in a chat, and other small steps. A plain "yes" is enough."""
        if self.from_phone:
            answer = self._ask_phone(question, voice.yes_no_or_change if change else voice.yes_or_no,
                                     [("Yes", True), ("No", False), *([("Stop", "stop")] if change else [])])
            return answer if change else answer is True

        def listen(ended):
            return self._hear_answer(ended, voice.yes_no_or_change if change else voice.yes_or_no)

        hint = ('I\'m listening: say "yes" or "no".' if not change else
                'I\'m listening: say "yes", "send it", "no" or "stop". To change it, say "say that ..."')
        self.speaker.say(question)
        answer = self.app.ask(f"{question}\n\n{hint}", listen)
        self.speaker.stop()
        self.app.set_note(self.usage.text())
        return answer if change else answer is True

    def ask_text_aloud(self, question):
        """Asks for something in words. The owner can type it, or just say it."""
        gemini = self._gemini()

        def listen(ended, offer):
            if self.from_phone:
                return self.phone.ask(question, ended, lambda text: "" if text.lower().strip(" .") in ("cancel", "never mind") else text)
            try:
                return voice.hear_words(ended, offer, question, self.config["voice"], self.switch, gemini, self.usage.count)
            except Stopped:
                pass
            except ProviderError as error:
                self.app.say(f"I can't hear your answer, so please type it. {error}")
            except Exception:
                self.log.exception("failed: hearing the answer")

        if not self.from_phone:
            self.speaker.say(question)
        answer = self.app.ask_text(question, listen)
        self.speaker.stop()
        self.app.set_note(self.usage.text())
        return answer

    def reply_for_me(self, hands, who, goal, lessons):
        """Answers one person's messages until the owner stops it."""
        from .replies import Replies

        def draft(*what):
            try:
                return self.provider.decide(*what, self.switch)
            finally:
                self.app.set_note(self.usage.text())

        def show(text):
            self.app.step(text)
            self.app.set_active(f"{text[:70]}  ·  Ctrl+Alt+Q stops")

        return Replies(hands, goal, draft, lambda question: self.ask_aloud(question, change=True), self.ask_text_aloud,
                       show, self.config["chats"]["reply_minutes"], lessons).run(who)

    def command(self, hands, action, path):
        return self.documents.run(hands, action, path)

    @property
    def documents(self):
        from .documents.jobs import Documents
        return Documents(self.config["files"]["folders"], self.config["blocked"]["title_words"], ROOT / "data")

    def _researcher(self):
        return Researcher(self.config["research"], self.provider, self.memory, self.usage.count)

    def look_up(self, question):
        return self._researcher().look_up(question, self.switch)

    def study(self, question):
        """Searches in the background, so the next command can start straight away."""
        switch, phone, chat = StopSwitch(), self.from_phone, self.chat
        self.studies.add(switch)

        def work():
            try:
                answer = self._researcher().look_up(question, switch)
            except Stopped:
                return
            except ProviderError as error:
                answer = str(error)
            except Exception:
                self.log.exception("failed: study")
                answer = "Something went wrong while looking that up. Details are in logs/backflip.log."
            finally:
                self.studies.discard(switch)
            self._tell(f"About \"{question}\": {answer}", chat=chat)
            self.app.show_reply(answer, question)
            if not phone and (self.waiting or not self._busy()):
                self.speaker.say(answer)
            if phone:
                self.phone.send(answer)
            self.app.set_note(self.usage.text())

        threading.Thread(target=work, daemon=True).start()

    def _apps(self):
        found = start_menu() if self.config["use_start_menu"] else {}
        return {**found, **self.config["apps"]}

    def _work_on(self, goal, trial=None):
        """Does what the user asked. In a test run, the trial answers the questions instead of the user."""
        if trial:
            return self._carry_out(goal, trial)[0]
        words = own_words(goal)
        task = self.history.start_task(self.chat, words, "phone" if self.from_phone else "PC") if self.chat else None
        self.app.begin_task(words, self.chat)
        self.app.set_status(PLANNING)
        state, reply = "failed", ""
        try:
            reply, worked = self._carry_out(goal, task=task)
            state = "completed" if worked else "stopped"
            return reply
        except Stopped:
            state = "stopped"
            raise
        finally:
            self.app.set_pausing(False)
            self.app.set_status(COMPLETED if state == "completed" else IDLE)
            if task:
                self.history.end_task(task, state, reply.removeprefix("Backflip: "))

    def _carry_out(self, goal, trial=None, task=None):
        """Returns (the reply, whether the goal was reached)."""
        name, steps = None, [goal]
        if not trial:
            reply = (self.shortcuts.answer(goal, self.ask_aloud, self.ask_text_aloud)
                     or self.lessons.answer(goal, self.ask_aloud))
            if reply:
                self.log.info("lessons or shortcuts: answered")
                return f"Backflip: {reply}", True
            name, steps = self.shortcuts.find(goal) or (None, [goal])
        self.app.set_active("Getting ready  ·  Ctrl+Alt+Q stops")
        from .actions import Hands
        from .agents.computer_agent import Agent
        if not self.provider:
            keys_present()  # reads .env again, in case a key was just added
            self.provider = make_provider(self.config, self.usage.count, self.app.say)

        agent = None

        def show(step):
            self.app.set_status(EXECUTING)
            self.app.step(step)
            kind = agent.action["action"]
            if task:
                self.history.add_step(task, STEP_NAMES.get(kind, kind))
            if kind == "open_app":
                self.history.count_app(agent.action["name"].strip().lower())
            self.app.set_active(f"{step[:70]}  ·  Ctrl+Alt+Q stops")

        drawings = []

        def draw(*what):
            drawings.append(what)
            self.app.draw(*what)

        apps = self._apps()

        def new_hands():
            return Hands(self.switch, self.blocklist, trial.ask if trial else self.ask_carefully, apps, draw=draw,
                         move_banner=self.app.move_banner, ask_aloud=None if trial else self.ask_aloud,
                         one_window=self.config["one_window"])

        def new_agent(kind, hands):
            nonlocal agent
            agent = kind(hands, self.provider, trial.ask_text if trial else self.ask_text_aloud, show,
                         self.config["ai"]["max_steps"], self)
            return agent

        def run(goal):
            """Does one command on the screen. Returns (the reply, whether it worked)."""
            make_room()
            return new_agent(Agent, new_hands()).run(goal), agent.worked

        minimised = False

        def make_room():
            """The agent works in the user's own window, so ours goes to the taskbar if it is in front."""
            nonlocal minimised
            window = active_window()
            if not window or window.pid == os.getpid():
                minimised = True
                self.app.minimise()
            for turn in range(20):  # wait up to 2 seconds for the user's own window to come forward
                self.switch.sleep(0.1)
                if turn == 5:
                    go_to_last_used()
                window = active_window()
                if window and window.pid != os.getpid():
                    break

        try:
            plan = None if trial or name else self._plan(goal)
            if name:
                reply, worked = self._run_steps(name, steps, run)
            elif isinstance(plan, str):
                reply, worked = plan, True
            elif plan:
                reply, worked = self._run_plan(goal, plan, task, new_agent, new_hands, make_room)
            else:
                reply, worked = run(goal)
            if drawings:
                self.app.show_reply(reply)
            return f"Backflip: {reply}", worked
        finally:
            if minimised and not drawings and not trial:  # our window would cover what was marked
                self.app.bring_back()
            self.app.set_note(self.usage.text())

    def _plan(self, goal):
        """The tasks for a command with several jobs, or None when one agent on the screen can do it all.
        A text is the answer itself, when nothing has to be done."""
        earlier = []
        talk = may_be_talk(goal)
        if self.chat and (refers_back(goal) or talk or self.live):  # "it" can mean something from the last hour of this chat
            said = [m for m in self.history.messages(self.chat, 7)[:-1] if time.time() - m["at"] < 3600]
            earlier = [("Backflip" if m["who"] == "backflip" else "Owner", m["text"]) for m in said]
        if not earlier and not talk and not may_need_a_plan(goal):
            return None
        self.app.set_active("Planning  ·  Ctrl+Alt+Q stops")
        try:
            planner = Planner(self.provider, self.switch, self.taught(goal))
            tasks = planner.plan(goal, earlier)
        except ValueError as error:
            self.log.warning("planner: %s, so the computer agent gets the whole command", error)
            return None
        self.log.info("planner: %s", [task.agent for task in tasks] or "just an answer")
        if not tasks:
            return planner.reply
        if len(tasks) == 1 and tasks[0].agent == "computer" and not earlier:
            return None  # the owner's own words are better than the planner's
        return tasks

    def _run_plan(self, goal, plan, saved, new_agent, new_hands, make_room):
        """Gives each task to its agent. Returns (the reply, whether everything was done)."""
        from .agents.computer_agent import Agent
        from .agents.browser_agent import BrowserAgent
        from .agents.clients_agent import ClientsAgent
        from .agents.file_agent import FileAgent
        from .agents.research_agent import ResearchAgent
        from .core.executor import Team
        from .core.verifier import Verifier
        hands = new_hands()  # one for all screen tasks, so that it knows what it has sent already
        begun = []

        def show(tasks):
            self.app.show_plan([(AGENTS[t.agent], t.text, t.state) for t in tasks])
            for number, task in enumerate(tasks, 1):
                if task.state == "working" and task not in begun:
                    begun.append(task)
                    if len(tasks) > 1:
                        line = f"Task {number} of {len(tasks)}, {AGENTS[task.agent]} agent"
                        self.app.step(line)
                        if saved:
                            self.history.add_step(saved, line)

        def on_screen(text, background, results):
            make_room()
            agent = new_agent(Agent, hands)
            return agent.run(text, goal, background, results), agent.worked, agent.owner_said_no

        def in_files(text, background, results):
            agent = new_agent(FileAgent, new_hands())
            agent.max_steps = self.config["files"]["max_steps"]
            return agent.run(text, goal, background, results), agent.worked, agent.owner_said_no

        def in_browser(text, background, results):
            def make(*parts):
                hands, provider, ask_text, show, _, tools = parts
                return BrowserAgent(hands, provider, ask_text, show, self.config["browser"]["max_steps"], tools, self.browser)

            agent = new_agent(make, new_hands())
            return agent.run(text, goal, background, results), agent.worked, agent.owner_said_no

        def on_the_web(text, background, results):
            self.app.set_status(EXECUTING)
            self.app.step("Searching the web")
            self.app.set_active("Searching the web  ·  Ctrl+Alt+Q stops")
            if saved:
                self.history.add_step(saved, "Searched the web")
            return *ResearchAgent(self._researcher(), self.switch).run(text, background if results else ""), False

        def for_clients(text, background, results):
            def show(step):
                self.app.set_status(EXECUTING)
                self.app.step(step)
                self.app.set_active(f"{step[:70]}  ·  Ctrl+Alt+Q stops")
                if saved:
                    self.history.add_step(saved, step.split(" for ")[0] if step.startswith("Searching") else "Checked a website" if "Checking" in step else step)

            agent = ClientsAgent(self.provider, self.browser, self._researcher(), self.documents, new_hands(), self.ask_text_aloud, show, self.taught(goal))
            return agent.run(text, own_words(goal))

        agents = {"computer": on_screen, "files": in_files, "research": on_the_web, "browser": in_browser, "clients": for_clients}
        planner = Planner(self.provider, self.switch, self.taught(goal))
        return Team(planner, Verifier(self.provider, self.switch), agents, self.switch, show).run(goal, plan)

    def _run_steps(self, name, steps, run):
        """Runs a shortcut. A step can need the one before it, so it stops at the first that does not work."""
        done = []
        for number, step in enumerate(steps, 1):
            self.switch.check()
            self.app.step(f"Step {number} of {len(steps)}: {step}")
            reply, worked = run(step)
            self.log.info("shortcut: step %s of %s worked: %s", number, len(steps), worked)
            done.append(f"{number}. {reply}")
            if not worked:
                left = f" I left out the {len(steps) - number} after it." if number < len(steps) else ""
                return f'"{name}" stopped at step {number} of {len(steps)}.{left}\n' + "\n".join(done), False
        return f'"{name}" is done.\n' + "\n".join(done), True

    def on_test(self, name):
        if not self._busy():
            self.chat = None  # tests are not kept in a chat
        if name == "stop":
            from .actions import circle_mouse
            self.start_task("Moving the mouse", lambda: circle_mouse(self.switch))
        elif name == "confirm":
            self.start_task("Asking first", self._test_confirm)
        elif name == "control":
            self.start_task("Practising in Notepad", self._test_control)
        elif name == "groq":
            self.start_task("Testing the Groq backup", self._test_groq)
        elif name == "tasks":
            self.start_task("Testing", self._test_tasks)
        elif name == "block":
            self.start_task("Checking the active window", self._test_block)

    def _test_control(self):
        from . import practice
        from .actions import BadAction, Hands, Refused
        hands = Hands(self.switch, self.blocklist, self.ask_carefully, self.config["apps"])
        self.app.say("Hands off the mouse and keyboard for about 30 seconds, please.")
        try:
            practice.run(hands, self.app.say)
        except (BadAction, Refused) as error:
            self.log.info("practice: refused: %s", error)
            self.app.say(f"Stopped early: {error}.")

    def _test_tasks(self):
        from . import trials
        self.app.say("I will repeat the test tasks for a while. Please leave the mouse and keyboard alone. "
                     "Ctrl+Alt+Q stops, and pressing the button again goes on from there. I answer No to every "
                     "question myself, so nothing is sent or deleted.")
        self.app.minimise()
        try:
            return trials.run_all(self._work_on, self.switch, self.app.say)
        finally:
            self.app.say(trials.summary(trials.load()))
            self.app.bring_back()

    def _test_groq(self):
        from PIL import Image
        from .agents.computer_agent import SCHEMA
        from .providers.groq import Groq
        keys_present()
        groq = Groq(self.config["ai"]["groq"]["models"], self.usage.count)
        answer = groq.decide("Choose one action.", "The goal is reached. Choose done. As the summary, name the "
                             "colour of the picture.", Image.new("RGB", (200, 200), "blue"), SCHEMA, self.switch)
        self.app.set_note(self.usage.text())
        self.log.info("groq test: %s", answer)
        works = answer.get("action") == "done" and "blue" in answer.get("summary", "").lower()
        return "Groq works. It saw the blue test picture." if works else f"Groq gave an odd answer: {answer}"

    def _test_confirm(self):
        answer = self.ask_carefully('Pretend I am about to delete "test.txt". Go ahead?')
        self.switch.check()
        self.app.say("You said yes. Nothing was deleted." if answer else "You said no, or did not answer.")

    def _test_block(self):
        self.app.say("Click on another window now. I will check it in 4 seconds.")
        self.switch.sleep(4)
        window = active_window()
        reason = self.blocklist.reason(window)
        name = window.process if window else "Unknown window"
        self.app.say(f"{name}: BLOCKED, because {reason}." if reason else f"{name}: allowed.")

    def run(self):
        self.hotkey.start()
        self.talk_key.start()
        self.app.set_note(self.usage.text())
        keys = keys_present()
        missing = [name.title() for name, found in keys.items() if not found]
        self.app.say("Type what you want done, or hold Ctrl+Alt+Space and say it.")
        self.app.say('To teach me, start with "Remember", such as "Remember: to do X, first do Y".')
        self.app.say('To save steps under a name: New shortcut "start work": open Chrome; open Obsidian')
        if missing:
            self.app.say(f"No {' or '.join(missing)} key in .env yet. Commands need the Gemini key.")
        threading.Thread(target=self._resume_phone, daemon=True).start()
        try:
            self.app.run()
        finally:
            self.phone.stop()
            self.hotkey.stop()
            self.talk_key.stop()
            self.browser.close()
            self.history.close()


def check():
    """Used after building Backflip.exe: loads every part and opens the window for a moment."""
    from . import controls, practice, voice  # noqa: F401
    from .agents import browser_agent, file_agent, research_agent  # noqa: F401
    from .core import executor, verifier  # noqa: F401
    from .documents import jobs  # noqa: F401
    from playwright import sync_api  # noqa: F401
    import docx
    import openpyxl
    import pypdf  # noqa: F401
    docx.Document()  # these two need files of their own
    openpyxl.Workbook()
    from .providers import gemini, groq  # noqa: F401
    if ON_WINDOWS:
        import sounddevice
        import uiautomation
        import winrt.windows.graphics.imaging
        import winrt.windows.media.ocr  # noqa: F401
        from . import ocr
        ocr.engine()  # writes in the log whether this Windows can do it
        sounddevice.query_devices()
        with uiautomation.UIAutomationInitializerInThread():
            uiautomation.GetRootControl().GetChildren()
    backflip = Backflip()
    backflip.app.close_after(1.5)
    log, window = backflip.log, type(backflip.app).__module__
    backflip.run()
    log.info("check: every part loaded, window %s", window)


def main():
    set_app_id()
    if "--check" in sys.argv:
        check()
    elif not already_open():
        Backflip().run()

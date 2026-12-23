"""Starts the app and joins the parts together."""
import os
import re
import sys
import threading
import time

from . import files
from .apps import start_menu
from .config import keys_present, load_config, setup_logging
from .hotkey import listen, listen_while_held
from .lessons import Lessons
from .memory import Memory
from .providers import ProviderError, make_provider
from .research import Researcher
from .safety import MOVED, Blocklist, Stopped, StopSwitch
from .ui import App
from .usage import Usage
from .windows import ON_WINDOWS, active_window, already_open, go_to_last_used, set_app_id, set_dpi_aware

STOP_LISTENING = re.compile(r"\W*(?:please\W+)?(?:stop|quit|end|turn off)\W+(?:the\W+)?listening\b", re.IGNORECASE)


class Backflip:
    def __init__(self):
        set_dpi_aware()
        self.log = setup_logging()
        self.config = load_config()
        self.switch = StopSwitch()
        self.blocklist = Blocklist(self.config)
        self.worker = None
        self.usage = Usage(self.config)
        self.provider = None  # made on the first command, then kept
        self.memory, self.lessons = Memory(), Lessons()
        self.studies = set()  # the stop switches of searches running in the background
        self.app = App(self.on_command, self.stop, self.on_test,
                       self.config["confirm"]["timeout_seconds"], self.on_live)
        self.hotkey = listen(self.config["hotkeys"]["stop"], self.stop)
        self.talk_key = listen_while_held(self.config["hotkeys"]["talk"],
                                          lambda: self.on_talk(True), lambda: self.on_talk(False))
        self.let_go = threading.Event()  # set when the talk key is released
        self.live = self.waiting = False  # listening is on, and it is waiting for somebody to speak
        self.typed, self.end_wait = None, threading.Event()

    def stop(self):
        # The switch goes first, so stopping never waits for the window.
        self.switch.stop()
        for switch in list(self.studies):
            switch.stop()
        self.app.cancel_confirm()

    def start_task(self, label, func, spoken=False):
        """Runs func in the background. For spoken tasks, the result also appears on the screen."""
        def tell(text):
            self.app.say(text)
            if spoken:
                self.app.show_reply(text.removeprefix("Backflip: "))

        if self.worker and self.worker.is_alive():
            self.app.say("Still busy. Press Ctrl+Alt+Q to stop the current task.")
            return
        self.switch.reset()

        def work():
            self.log.info("start: %s", label)
            self.app.set_active(f"{label}  ·  Ctrl+Alt+Q stops")
            try:
                tell(func() or f"{label}: finished.")
                self.log.info("finished: %s", label)
            except Stopped:
                tell(f"Stopped, because {self.switch.reason}.")
                self.log.info("stopped: %s, because %s", label, self.switch.reason)
            except ProviderError as error:
                tell(str(error))
                self.log.warning("provider: %s", error)
            except Exception:
                tell(f"{label}: something went wrong. Details are in logs/backflip.log.")
                self.log.exception("failed: %s", label)
            finally:
                self.app.set_active(None)

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def on_command(self, text):
        self.app.say(f"You: {text}")
        if self.waiting:  # the listening task runs it, and then goes on listening
            self.typed = text
            self.end_wait.set()
            return
        self.start_task("Working", lambda: self._work_on(text))

    def on_talk(self, down):
        """The talk key went down or up. Must return at once."""
        if not down:
            self.let_go.set()
        elif not (self.worker and self.worker.is_alive()):
            self.let_go.clear()
            self.start_task("Listening", self._listen, spoken=True)

    def _listen(self):
        from . import voice
        self.app.set_active("Listening  ·  let go when you have finished")
        sound = voice.record(self.let_go, self.switch)
        if voice.is_silent(sound):
            return "I didn't hear anything. Hold the keys down while you speak."
        return self._run_spoken(sound)

    def on_live(self):
        """The Listen button turns listening on or off."""
        if self.live:
            self.live = False
            self.end_wait.set()
            self.app.set_live(False)
        elif self.worker and self.worker.is_alive():
            self.app.say("Still busy. Press Listen again when this is finished.")
        else:
            self.live = True
            self.app.set_live(True)
            self.start_task("Listening", self._listen_live)

    def _listen_live(self):
        """Hears one command after another until it is turned off."""
        from . import voice
        limit, failed = self.config["voice"]["live_minutes"] * 60, 0
        end = time.monotonic() + limit
        self.app.say("I'm listening. Just speak, and stop for a moment when you have finished.")
        try:
            while self.live:
                self.app.set_active("Listening  ·  just speak. Ctrl+Alt+Q turns this off")
                self.typed = None
                self.end_wait.clear()
                self.waiting = True
                if not self.live:  # it was turned off just now
                    break
                sound = voice.hear(self.end_wait, self.switch, end - time.monotonic())
                self.waiting = False
                if self.typed is None and sound is None:
                    if self.live:
                        return f"I stopped listening, because I heard no command for {limit / 60:g} minutes."
                    break
                try:
                    reply = self._run_spoken(sound, live=True) if self.typed is None else self._work_on(self.typed)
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
                    self.app.say(reply)
                    self.app.show_reply(reply.removeprefix("Backflip: "))
                    end = time.monotonic() + limit
            return "I stopped listening."
        finally:
            self.live = self.waiting = False
            self.app.set_live(False)

    def _run_spoken(self, sound, live=False):
        """Works out what was said, shows it, and does it. Returns None for talk that was not for Backflip."""
        from . import voice
        self.app.set_active("Working out what you said")
        keys_present()
        if not self.provider:
            self.provider = make_provider(self.config, self.usage.count, self.app.say)
        gemini = next((p for p in self.provider.providers if hasattr(p, "listen")), None)
        heard = voice.understand(sound, self.config["voice"], self.switch, gemini, self.usage.count, live)
        self.app.set_note(self.usage.text())
        if live and not (heard.words and heard.for_me):
            self.log.info("voice: talk that was not for me")  # never what was said
            return None
        if live and STOP_LISTENING.match(heard.command):
            self.live = False
            return None
        if not heard.words:
            return "I couldn't make out any words. Please try again."
        self.app.say(f"You said: {heard.words}")
        self.app.set_active("Check what I heard  ·  Ctrl+Alt+Q cancels")
        choice = self.app.show_heard(heard, self.config["voice"]["run_after_seconds"], self.switch,
                                     unsure_seconds=15 if live else 60,
                                     listen=lambda ended, busy: self._hear_answer(ended, voice.run_or_not, busy))
        if choice != "run":
            return "OK, I won't run that." if choice == "cancel" else "Change the words, then press Enter."
        return self._work_on(heard.goal)

    # ---- what the agent can use besides the mouse and keyboard ----
    def recall(self, goal):
        return self.memory.recall(goal)

    def taught(self, goal):
        return self.lessons.recall(goal)

    def find_file(self, name):
        return files.find(name, self.config["files"]["folders"])

    def _hear_answer(self, ended, understand_words, busy=None, hint='say "yes" or "no"'):
        """Listens for a short answer while a pop-up is open. Clicking always works too."""
        from . import voice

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
        from . import voice
        first = question.split("\n")[0].lower()
        word = "delete" if "recycle bin" in first or "delete" in first else "close" if "to close" in first else "do"
        hint = f'say "yes, {word} it" or "no"'
        answer = self.app.ask(f"{question}\n\nI'm listening: {hint}.",
                              lambda ended: self._hear_answer(ended, voice.yes_with(word), hint=hint))
        self.app.set_note(self.usage.text())
        return answer is True

    def ask_aloud(self, question, change=False):
        """Asks before sending in a chat, and other small steps. A plain "yes" is enough."""
        from . import voice

        def listen(ended):
            return self._hear_answer(ended, voice.yes_no_or_change if change else voice.yes_or_no)

        hint = ('I\'m listening: say "yes" or "no".' if not change else
                'I\'m listening: say "yes", "send it", "no" or "stop". To change it, say "say that ..."')
        answer = self.app.ask(f"{question}\n\n{hint}", listen)
        self.app.set_note(self.usage.text())
        return answer if change else answer is True

    def ask_text_aloud(self, question):
        """Asks for something in words. The owner can type it, or just say it."""
        from . import voice
        gemini = next((p for p in self.provider.providers if hasattr(p, "listen")), None)

        def listen(ended, offer):
            try:
                return voice.hear_words(ended, offer, question, self.config["voice"], self.switch, gemini, self.usage.count)
            except Stopped:
                pass
            except ProviderError as error:
                self.app.say(f"I can't hear your answer, so please type it. {error}")
            except Exception:
                self.log.exception("failed: hearing the answer")

        answer = self.app.ask_text(question, listen)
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
            self.app.say(f"  {text}")
            self.app.set_active(f"{text[:70]}  ·  Ctrl+Alt+Q stops")

        return Replies(hands, goal, draft, lambda question: self.ask_aloud(question, change=True), self.ask_text_aloud,
                       show, self.config["chats"]["reply_minutes"], lessons).run(who)

    def command(self, hands, action, path):
        from .commands import Commands
        return Commands(self.config["files"]["folders"], self.config["blocked"]["title_words"]).run(hands, action, path)

    def _researcher(self):
        return Researcher(self.config["research"], self.provider, self.memory, self.usage.count)

    def look_up(self, question):
        return self._researcher().look_up(question, self.switch)

    def study(self, question):
        """Searches in the background, so the next command can start straight away."""
        switch = StopSwitch()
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
            self.app.say(f"About \"{question}\": {answer}")
            self.app.show_reply(answer, question)
            self.app.set_note(self.usage.text())

        threading.Thread(target=work, daemon=True).start()

    def _apps(self):
        found = start_menu() if self.config["use_start_menu"] else {}
        return {**found, **self.config["apps"]}

    def _work_on(self, goal, trial=None):
        """Does what the user asked. In a test run, the trial answers the questions instead of the user."""
        if not trial:
            reply = self.lessons.answer(goal, self.ask_aloud)
            if reply:
                self.log.info("lessons: answered")
                return f"Backflip: {reply}"
        self.app.set_active("Getting ready  ·  Ctrl+Alt+Q stops")
        from .actions import Hands
        from .agent import Agent
        if not self.provider:
            keys_present()  # reads .env again, in case a key was just added
            self.provider = make_provider(self.config, self.usage.count, self.app.say)

        def show(step):
            self.app.say(f"  {step}")
            self.app.set_active(f"{step[:70]}  ·  Ctrl+Alt+Q stops")

        drawings = []

        def draw(*what):
            drawings.append(what)
            self.app.draw(*what)

        hands = Hands(self.switch, self.blocklist, trial.ask if trial else self.ask_carefully, self._apps(), draw=draw,
                      move_banner=self.app.move_banner, ask_aloud=None if trial else self.ask_aloud)
        agent = Agent(hands, self.provider, trial.ask_text if trial else self.ask_text_aloud, show,
                      self.config["ai"]["max_steps"], self)
        window = active_window()
        in_the_way = not window or window.pid == os.getpid()
        if in_the_way:
            self.app.minimise()
        try:
            for turn in range(20):  # wait up to 2 seconds for the user's own window to come forward
                self.switch.sleep(0.1)
                if turn == 5:
                    go_to_last_used()
                window = active_window()
                if window and window.pid != os.getpid():
                    break
            reply = agent.run(goal)
            if drawings:
                self.app.show_reply(reply)
            return f"Backflip: {reply}"
        finally:
            if in_the_way and not drawings and not trial:  # our window would cover what was marked
                self.app.bring_back()
            self.app.set_note(self.usage.text())

    def on_test(self, name):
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
        from .agent import SCHEMA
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
        if missing:
            self.app.say(f"No {' or '.join(missing)} key in .env yet. Commands need the Gemini key.")
        try:
            self.app.run()
        finally:
            self.hotkey.stop()
            self.talk_key.stop()


def check():
    """Used after building Backflip.exe: loads every part and opens the window for a moment."""
    from . import agent, controls, practice, voice  # noqa: F401
    from .providers import gemini, groq  # noqa: F401
    if ON_WINDOWS:
        import sounddevice
        import uiautomation
        sounddevice.query_devices()
        with uiautomation.UIAutomationInitializerInThread():
            uiautomation.GetRootControl().GetChildren()
    backflip = Backflip()
    backflip.app.root.after(1500, backflip.app.close)
    backflip.run()
    backflip.log.info("check: every part loaded")


def main():
    set_app_id()
    if "--check" in sys.argv:
        check()
    elif not already_open():
        Backflip().run()

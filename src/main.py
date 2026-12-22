"""Starts the app and joins the parts together."""
import threading

from .config import keys_present, load_config, setup_logging
from .hotkey import listen
from .safety import Blocklist, Stopped, StopSwitch
from .ui import App
from .windows import active_window, set_dpi_aware


class Backflip:
    def __init__(self):
        set_dpi_aware()
        self.log = setup_logging()
        self.config = load_config()
        self.switch = StopSwitch()
        self.blocklist = Blocklist(self.config)
        self.worker = None
        self.app = App(self.on_command, self.stop, self.on_test,
                       self.config["confirm"]["timeout_seconds"])
        self.hotkey = listen(self.config["hotkeys"]["stop"], self.stop)

    def stop(self):
        # The switch goes first, so stopping never waits for the window.
        self.switch.stop()
        self.app.cancel_confirm()

    def start_task(self, label, func):
        if self.worker and self.worker.is_alive():
            self.app.say("Still busy. Press Ctrl+Alt+Q to stop the current task.")
            return
        self.switch.reset()

        def work():
            self.log.info("start: %s", label)
            self.app.set_active(f"{label}  ·  Ctrl+Alt+Q stops")
            try:
                func()
                self.app.say(f"{label}: finished.")
                self.log.info("finished: %s", label)
            except Stopped:
                self.app.say(f"{label}: stopped.")
                self.log.info("stopped: %s", label)
            except Exception:
                self.app.say(f"{label}: something went wrong. Details are in logs/backflip.log.")
                self.log.exception("failed: %s", label)
            finally:
                self.app.set_active(None)

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def on_command(self, text):
        self.app.say(f"You: {text}")
        self.app.say("I can't act on commands yet. The AI is added in phase 3.")

    def on_test(self, name):
        if name == "stop":
            from .actions import circle_mouse
            self.start_task("Moving the mouse", lambda: circle_mouse(self.switch))
        elif name == "confirm":
            self.start_task("Asking first", self._test_confirm)
        elif name == "control":
            self.start_task("Practising in Notepad", self._test_control)
        elif name == "block":
            self.start_task("Checking the active window", self._test_block)

    def _test_control(self):
        from . import practice
        from .actions import BadAction, Hands, Refused
        hands = Hands(self.switch, self.blocklist, self.app.ask, self.config["apps"])
        self.app.say("Hands off the mouse and keyboard for about 30 seconds, please.")
        try:
            practice.run(hands, self.app.say)
        except (BadAction, Refused) as error:
            self.log.info("practice: refused: %s", error)
            self.app.say(f"Stopped early: {error}.")

    def _test_confirm(self):
        answer = self.app.ask('Pretend I am about to delete "test.txt". Go ahead?')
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
        keys = keys_present()
        missing = [name.title() for name, found in keys.items() if not found]
        self.app.say("Phase 2: mouse and keyboard. Use the test buttons below.")
        if missing:
            self.app.say(f"No {' or '.join(missing)} key in .env yet. That is fine until phase 3.")
        try:
            self.app.run()
        finally:
            self.hotkey.stop()


def main():
    Backflip().run()

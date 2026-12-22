"""Stop switch, blocked windows, and the rules for asking first.

These rules live in code on purpose. The AI model cannot change them.
"""
import os
import re
import threading


class Stopped(Exception):
    """Raised inside a task when the user stops it."""


class StopSwitch:
    """One switch that every task checks. Safe to use from any thread."""

    def __init__(self):
        self._event = threading.Event()
        self.reason = ""

    def stop(self, reason="you pressed stop"):
        if not self._event.is_set():
            self.reason = reason
        self._event.set()

    def reset(self):
        self._event.clear()

    @property
    def is_stopped(self):
        return self._event.is_set()

    def check(self):
        if self._event.is_set():
            raise Stopped()

    def sleep(self, seconds):
        """Like time.sleep, but ends at once when stopped."""
        if self._event.wait(seconds):
            raise Stopped()

    def wait_for(self, func):
        """Runs something slow, such as a web request, but gives up on it when stopped."""
        done, box = threading.Event(), {}

        def work():
            try:
                box["result"] = func()
            except Exception as error:
                box["error"] = error
            done.set()

        threading.Thread(target=work, daemon=True).start()
        while not done.wait(0.05):
            self.check()
        self.check()
        if "error" in box:
            raise box["error"]
        return box["result"]


def _has_word(text, words):
    return next(
        (w for w in words if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text, re.IGNORECASE)), None
    )


# Never usable, whatever config.yaml says: from here the agent could run any command.
COMMAND_WINDOWS = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "openconsole.exe", "conhost.exe",
    "wt.exe", "powershell_ise.exe", "regedit.exe", "sechealthui.exe",
}


class Blocklist:
    def __init__(self, config):
        blocked, chats = config["blocked"], config["chats"]
        known = chats["known"]
        everything = known["processes"] + known["title_words"]
        allowed = everything if chats["allowed"] == "all" else chats["allowed"]
        self._allowed = {name.lower() for name in allowed}
        self._processes = {p.lower() for p in blocked["processes"]}
        self._words = list(blocked["title_words"])
        self._chat_processes = {p.lower() for p in known["processes"]}
        self._chat_words = list(known["title_words"])

    def is_chat(self, window):
        """True in any known chat app, so that review() asks before each send."""
        return window.process.lower() in self._chat_processes or bool(
            _has_word(window.title, self._chat_words))

    def reason(self, window):
        """Returns why this window is off limits, or None if it is fine."""
        if window is None:
            return "Windows would not say which app is active"
        process = window.process.lower()
        if window.pid == os.getpid():
            return "it is Backflip's own window"
        if process in COMMAND_WINDOWS or (process == "explorer.exe" and window.title == "Run"):
            return "it could run commands or change Windows security"
        if process == "explorer.exe" and window.title == "Program Manager":
            return "it is the desktop, and a picture of it would show every open window"
        if process in self._processes:
            return f"{window.process} is on your blocked list"
        word = _has_word(window.title, self._words)
        if word:
            return f'the window title contains "{word}"'
        words = [w for w in self._chat_words if w.lower() not in self._allowed]
        if process in self._chat_processes - self._allowed or _has_word(window.title, words):
            return "this chat app is not on your allowed list"
        return None


RISKY_WORDS = [
    "send", "post", "publish", "share", "submit", "reply", "delete", "remove", "erase",
    "format", "buy", "purchase", "order", "checkout", "subscribe", "install", "uninstall",
    "don't save", "discard", "reset", "turn off", "disable", "apply", "clear", "empty", "block",
    "log out", "sign out", "leave group", "exit group", "unfriend",
]
REFUSED_KEYS = [{"win", "r"}, {"win", "x"}]  # the Run box and the admin menu
RISKY_KEYS = [
    {"delete"}, {"shift", "delete"}, {"alt", "f4"}, {"ctrl", "w"}, {"ctrl", "enter"},
]


def _is_card_number(text):
    for match in re.findall(r"(?:\d[ -]?){13,19}", text):
        digits = [int(c) for c in match if c.isdigit()][::-1]
        total = sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for i, d in enumerate(digits))
        if total % 10 == 0:
            return True
    return False


# Clicking these could weaken the PC's protection, so the agent never does.
NEVER_WORDS = ["windows security", "virus & threat protection", "firewall & network protection", "real-time protection",
               "tamper protection", "microsoft defender", "smartscreen", "user account control"]
# In Windows Settings these only move around. Everything else there changes something.
HARMLESS_IN_SETTINGS = ("ListItem", "Hyperlink", "TreeItem", "TabItem", "Edit")


def is_settings(window):
    return window.process.lower() == "systemsettings.exe" or (
        window.process.lower() == "applicationframehost.exe" and window.title.lower() == "settings")


def is_calculator_clear(window, name):
    """Clear and Clear entry in Calculator only empty the sum."""
    return window.title.lower() == "calculator" and name.lower() in ("clear", "clear entry")


def sends(action, target_name=""):
    """True for the steps that normally send a chat message."""
    if action.get("action") == "press_keys":
        keys = action.get("keys", [])
        keys = keys.split("+") if isinstance(keys, str) else keys
        return any(k.strip(" ").lower() in ("enter", "return", "\n", "\r") for k in keys)
    return action.get("action") in ("click", "double_click") and bool(_has_word(target_name, ["send"]))


def review(action, target_name="", in_chat=False):
    """Returns "allow", "ask" or "refuse" for one action.

    The model's own "risk" value can make this stricter, never looser.
    """
    kind = action.get("action")
    if kind == "type_text":
        text = action.get("text", "")
        if _is_card_number(text):
            return "refuse"
    if kind == "press_keys":
        keys = action.get("keys", [])
        keys = {k.strip().lower() for k in (keys.split("+") if isinstance(keys, str) else keys)}
        keys = {{"winleft": "win", "winright": "win", "ctrlleft": "ctrl", "ctrlright": "ctrl", "altleft": "alt",
                 "altright": "alt", "shiftleft": "shift", "shiftright": "shift", "return": "enter",
                 "del": "delete", "\n": "enter", "\r": "enter"}.get(k, k) for k in keys}
        if any(refused <= keys for refused in REFUSED_KEYS):
            return "refuse"
        if keys in RISKY_KEYS or (in_chat and "enter" in keys):
            return "ask"
    if kind in ("click", "double_click", "right_click"):
        if _has_word(target_name, NEVER_WORDS):
            return "refuse"
        # In a chat, a button without a name could be the send button.
        if _has_word(target_name, RISKY_WORDS) or (in_chat and not target_name):
            return "ask"
    return "ask" if action.get("risk", "low") != "low" else "allow"

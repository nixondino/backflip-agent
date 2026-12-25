"""Stop switch, blocked windows, and the rules for asking first.

These rules live in code on purpose. The AI model cannot change them.
"""
import difflib
import os
import re
import threading


class Stopped(Exception):
    """Raised inside a task when the user stops it."""


MOVED = "you moved the mouse"


class StopSwitch:
    """One switch that every task checks. Safe to use from any thread."""

    def __init__(self):
        self._event = threading.Event()
        self._go_on = threading.Event()  # not set while paused
        self._go_on.set()
        self.reason = ""

    def stop(self, reason="you pressed stop"):
        if not self._event.is_set():
            self.reason = reason
        self._event.set()
        self._go_on.set()

    def reset(self):
        self._event.clear()
        self._go_on.set()

    def pause(self):
        """The task waits before its next step."""
        if not self._event.is_set():
            self._go_on.clear()

    def resume(self):
        self._go_on.set()

    @property
    def is_paused(self):
        return not self._go_on.is_set()

    def between_steps(self):
        """Tasks call this between two steps. It waits here while paused."""
        self._go_on.wait()
        self.check()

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
    "log out", "sign out", "leave group", "exit group", "unfriend", "call",
]
CHAT_WORDS = ["huddle", "join", "answer", "accept", "dial", "ring"]  # these can start a call
ENDS_CALL = re.compile(r"(end|leave|cancel|decline|hang up)\b[\w\s]*", re.IGNORECASE)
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


# Words that say nothing about who a chat is with.
COMMON = set("""the and for with this that you your yourself own chat chats message messages send open click here
    contact group info profile details photo picture online last seen today yesterday typing recording video voice
    audio call calls search menu more options button window whatsapp telegram discord signal messenger teams slack
    new type minimise minimize maximise maximize restore close back select business account hello""".split())


def _name_words(text):
    return {w for w in re.findall(r"\w{3,}", text.lower()) if w not in COMMON}


def _alike(word, other):
    # Speech can spell a name a little differently.
    return word == other or (min(len(word), len(other)) >= 5
                             and difflib.SequenceMatcher(None, word, other).ratio() > 0.8)


def shares_a_word(text, other):
    """True if a telling word is in both."""
    return any(_alike(a, b) for a in _name_words(text) for b in _name_words(other))


def clean_name(name):
    """Some chat apps put a label such as "Contact info" before the name."""
    return re.sub(r"^(contact info|group info|profile details)[\s:,]+(?=\S)", "", name, flags=re.IGNORECASE)


def is_own_chat(name):
    return "(you)" in name.lower() or "message yourself" in name.lower()


def means_own_chat(text):
    return bool(re.search(r"\b(myself|my ?self|my own|my chat|my number|to me|me|you)\b|\b(your own|own chat)\b", text, re.IGNORECASE))


def same_number(text, name):
    """True if a phone number in the text is also in the name, whatever the spacing."""
    digits = re.sub(r"\D", "", name)
    return any(re.sub(r"\D", "", number)[-10:] in digits for number in re.findall(r"\+?\d[\d ()-]{5,}\d", text))


def match_chat(who, name):
    """How well a name on the screen fits the chat we want: 3 is exact, 0 is not at all."""
    if means_own_chat(who):
        return 3 if is_own_chat(name) else 0
    if same_number(who, name):
        return 3
    wanted, words = re.findall(r"\w+", who.lower()), re.findall(r"\w+", name.lower())
    if not wanted or not any(w.isalpha() for w in wanted) and len("".join(wanted)) > 6:
        return 0
    if wanted == words:
        return 3
    if len(words) >= len(wanted) and all(map(_alike, wanted, words)):
        return 2
    return 1 if all(any(_alike(w, other) for other in words) for w in wanted) else 0


def open_chat(names, goal):
    """The name of the open chat, and whether the owner asked for that chat."""
    names = [clean_name(name) for name in names]
    for name in names:
        if is_own_chat(name):
            return name, same_number(goal, name) or bool(
                re.search(r"\b(myself|my ?self|my own|my chat|my number|to me)\b", goal, re.IGNORECASE))
    asked_for = next((name for name in names if shares_a_word(name, goal) or same_number(goal, name)), None)
    return asked_for or next(filter(_name_words, names), ""), bool(asked_for)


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
        # In a chat, space presses the selected button, and ctrl+shift shortcuts can start a call.
        if keys in RISKY_KEYS or (in_chat and (keys & {"enter", "space"} or {"ctrl", "shift"} <= keys)):
            return "ask"
    if kind in ("click", "double_click", "right_click"):
        if _has_word(target_name, NEVER_WORDS):
            return "refuse"
        if in_chat and ENDS_CALL.fullmatch(target_name) and target_name.lower().endswith("call"):
            return "allow"
        if in_chat and _has_word(target_name, CHAT_WORDS):
            return "ask"
        # In a chat, a button without a name could be the send button.
        if _has_word(target_name, RISKY_WORDS) or (in_chat and not target_name):
            return "ask"
    return "ask" if action.get("risk", "low") != "low" else "allow"

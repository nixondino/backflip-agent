"""Mouse and keyboard. Every action is checked here before it happens."""
import logging
import math
import os
import re
import subprocess
import time
from collections import deque
from dataclasses import dataclass, field

import pyautogui
from pynput import keyboard, mouse

from . import chats, commands, controls, files, ocr, screen, windows
from .safety import HARMLESS_IN_SETTINGS, MOVED, Stopped, is_calculator_clear, is_own_chat, is_settings, open_chat, review, sends, shares_a_word

log = logging.getLogger("backflip")

pyautogui.FAILSAFE = True  # moving the mouse to a screen corner stops the agent
pyautogui.PAUSE = 0
GRAB_PIXELS = 40
CLICKS = ("click", "double_click", "right_click")
BROWSERS = ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe")
CHAT_APPS = ("whatsapp", "telegram", "discord", "signal", "messenger", "teams", "slack")  # the first is the usual one
MOST_CHAT_CLICKS = 3  # after that the model is only guessing, and a wrong click in a chat can do harm
SEND_IT = re.compile(r"\b(press|hit) enter\b|\bsend (it|this|that)\b", re.IGNORECASE)
EVERYONE = re.compile(r"\b(every ?one|every ?body|both|for all|unsend)\b", re.IGNORECASE)
SHAPES = ("circle", "box", "arrow")
AGAIN = re.compile(r"\b(twice|again|times|two|three|four|five|\d+ ?x)\b", re.IGNORECASE)  # the owner wants it more than once


class BadAction(Exception):
    """The action is not on the list, or is missing something."""


class Refused(Exception):
    """The safety rules or the user said no."""


class CannotDo(Refused):
    """Trying again would not help, so the user is told in these words."""


class Declined(Refused):
    """The user answered No in the confirm popup."""


@dataclass
class Observation:
    """What the agent saw just before it chose an action."""
    window: windows.WindowInfo
    controls: list = field(default_factory=list)
    image: object = None

    def control(self, control_id):
        return next((c for c in self.controls if c.id == control_id), None)


def _area(control):
    left, top, right, bottom = control.rect
    return (right - left) * (bottom - top)


def _words(text):
    return set(re.findall(r"\w+", text.lower()))


def _is_search(box):
    return bool(box) and "search" in box[0].lower()


def app_name(window):
    """Store apps all share one process, so their title is the name."""
    if window.process.lower() == "applicationframehost.exe":
        return window.title.lower()
    return re.sub(r"(\.root)?\.exe$", "", window.process.lower())


def is_app(window, name):
    """True if this window belongs to the app. A web page that only mentions it does not count."""
    if name in ("browser", "the browser", "web browser", "internet"):
        return window.process.lower() in BROWSERS
    app, title = app_name(window), window.title.lower()
    return (app in name.split() or title == name or title.endswith((f"- {name}", f"\u2013 {name}", f"\u2014 {name}"))
            or len(name) > 3 and app.startswith(name.replace(" ", "")))


def _number(value, low, high):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high


def _key_list(keys):
    keys = keys.split("+") if isinstance(keys, str) else keys
    return [str(k).strip().lower() for k in keys]


def validate(action, seen, apps):
    """Rejects anything outside the allowed list. Raises BadAction."""
    def need(ok, message):
        if not ok:
            raise BadAction(message)

    need(isinstance(action, dict), "The action must be a JSON object")
    kind = action.get("action")
    if kind in CLICKS or kind == "draw":
        need(kind in CLICKS or action.get("shape", "circle") in SHAPES, "Unknown shape")
        if action.get("control_id") is not None:
            need(seen.control(action["control_id"]), "There is no control with that id")
        else:
            need(_number(action.get("x"), 0, 1000) and _number(action.get("y"), 0, 1000),
                 "x and y must be from 0 to 1000")
    elif kind == "type_text":
        need(isinstance(action.get("text"), str) and action["text"], "text is missing")
        need(len(action["text"]) <= 5000, "text is too long")
        key = re.search(r"\{(enter|return|tab|esc|escape)\}\s*$", action["text"], re.IGNORECASE)
        need(not key, f"{key and key[0].strip()} would be typed as letters. Leave it out, and use press_keys in the next step")
    elif kind == "press_keys":
        need(isinstance(action.get("keys"), (str, list)) and action["keys"], "keys are missing")
        for key in _key_list(action["keys"]):
            need(key in pyautogui.KEYBOARD_KEYS, f'"{key[:20]}" is not a key. Use type_text to type text')
    elif kind == "scroll":
        need(action.get("direction") in ("up", "down", "left", "right"), "Unknown direction")
        need(_number(action.get("amount"), 1, 20), "amount must be from 1 to 20")
    elif kind == "open_app":
        need(isinstance(action.get("name"), str) and action["name"].lower() in apps,
             "That app is not on the allowed list")
    elif kind == "close_app":
        need(isinstance(action.get("name"), str) and len(action["name"].strip()) > 1, "name is missing")
    elif kind in ("open_chat", "send_message", "reply_for_me", "delete_message"):
        need(isinstance(action.get("name"), str) and action["name"].strip(), "name is missing: who is the chat with?")
        need(len(action["name"]) <= 60, "name is too long")
        need(action["name"].strip().lower() not in CHAT_APPS, "name must be who the chat is with, not the app")
        if kind == "send_message":
            need(isinstance(action.get("text"), str) and action["text"].strip(),
                 "send_message also needs text: the words of the message")
            need(len(action["text"]) <= 5000, "text is too long")
    elif kind == "find_file":
        need(isinstance(action.get("name"), str) and action["name"].strip(), "name is missing")
    elif kind in ("attach_file", "send_file"):
        need(kind == "attach_file" or str(action.get("name") or "").strip(), "name is missing: who is the chat with?")
        need(str(action.get("name") or "").strip().lower() not in CHAT_APPS or kind == "attach_file",
             "name must be who the chat is with, not the app")
        need(isinstance(action.get("file_id"), int), "file_id is missing. Use find_file first")
    elif kind in ("look_up", "study"):
        need(isinstance(action.get("query"), str) and action["query"].strip(), "query is missing")
    elif kind in commands.USES_FILE:
        need(isinstance(action.get("file_id"), int), "file_id is missing. Use find_file first")
        need(kind != "rename" or str(action.get("name") or "").strip(), "name is missing: the new name")
        need(kind != "move" or str(action.get("place") or "").strip(), "place is missing: the folder to move it to")
    elif kind in ("make_folder", "write_file"):
        need(kind == "make_folder" or isinstance(action.get("text"), str) and action["text"].strip(), "text is missing: what goes in the file")
        need(isinstance(action.get("name"), str) and action["name"].strip(), "name is missing")
        need(isinstance(action.get("place") or "", str), "place must be the name of a folder")
    elif kind == "open_website":
        need(isinstance(action.get("url"), str) and action["url"].strip(), "url is missing")
    elif kind == "search":
        need(isinstance(action.get("query"), str) and action["query"].strip(), "query is missing")
        need((action.get("site") or "google") in commands.SITES, "Unknown site")
    elif kind == "volume":
        need(_number(action.get("level"), 0, 100) or action.get("level") is None and action.get("direction") in ("up", "down"),
             "level must be from 0 to 100, or direction must be up or down")
    elif kind == "wait":
        need(_number(action.get("seconds"), 0, 10), "seconds must be from 0 to 10")
    elif kind == "ask_user":
        need(isinstance(action.get("question"), str), "question is missing")
    elif kind == "done":
        need(isinstance(action.get("summary"), str), "summary is missing")
    else:
        need(False, f"Unknown action: {kind}")


def to_pixels(x, y, rect):
    """Turns the 0-1000 scale into real pixels inside the window."""
    left, top, right, bottom = rect
    return (left + round(x / 1000 * (right - left - 1)), top + round(y / 1000 * (bottom - top - 1)))


def move_mouse(points, switch, step=0.01):
    """Moves along these points. A stop, a corner or a push by the user ends it."""
    last, pushes = None, deque(maxlen=5)
    try:
        for point in points:
            switch.check()
            if last:
                # Add up the last few moments, so a bump or a shaky touchpad is not a push.
                pushes.append(math.dist(pyautogui.position(), last))
                if sum(pushes) > GRAB_PIXELS:
                    switch.stop(MOVED)
                    raise Stopped()
            last = (round(point[0]), round(point[1]))
            pyautogui.moveTo(*last)
            switch.sleep(step)
    except pyautogui.FailSafeException:
        switch.stop("the mouse was in a screen corner")
        raise Stopped() from None


def circle_mouse(switch, seconds=20, step=0.01):
    """Moves the mouse in a circle so that stopping can be tested."""
    width, height = pyautogui.size()
    radius = min(width, height) / 5
    angles = (i * step * 2 for i in range(int(seconds / step)))
    move_mouse(((width / 2 + radius * math.cos(a), height / 2 + radius * math.sin(a)) for a in angles),
               switch, step)


def _has_area(window):
    left, top, right, bottom = window.rect
    return right > left and bottom > top


class Hands:
    def __init__(self, switch, blocklist, ask, apps, system=windows, eyes=controls, words=ocr.on_screen,
                 draw=lambda rect, shape, text: None, move_banner=lambda: None, ask_aloud=None, one_window=()):
        self.switch, self.blocklist, self.ask = switch, blocklist, ask
        self.ask_aloud = ask_aloud  # like ask, but a plain spoken yes is enough
        self.apps = {name.lower(): path for name, path in apps.items()}
        self.one_window = one_window  # apps that would start a second time instead of coming to the front
        self.system, self.eyes, self.words, self.draw, self.move_banner = system, eyes, words, draw, move_banner
        self.goal, self.doubted = "", set()  # what the owner asked for, and chats that did not match it
        self.opened = ""  # the chat that open_chat found for the owner
        self.chat_clicks = 0
        self.draft, self.attached = "", []  # what the agent has put in a chat but not sent
        self.sent, self.sent_to = [], []  # messages that left the box, and (who, what) of finished sends
        self._keyboard, self._mouse = keyboard.Controller(), mouse.Controller()

    # ---- used by chats.py ----
    Refused, CannotDo, Declined = Refused, CannotDo, Declined

    def look(self):
        return Observation(self._allowed_window())

    def same_window(self, window):
        """Stops here if another window came to the front, or this one moved."""
        return self._same_window(Observation(window))

    def click_at(self, point, window, kind="click"):
        self._same_window(Observation(window))
        self._click(kind, point, window)

    def type_into(self, text, window):
        self._type_letters(text, Observation(window), False)

    def _allowed_window(self):
        window = self.system.active_window()
        reason = self.blocklist.reason(window)
        if reason:
            raise Refused(f"I can't work in this window: {reason}")
        return window

    def _visible_window(self):
        window = self._allowed_window()
        if not _has_area(window):
            raise Refused("The active window is minimised or has nothing to see. Use open_app to go to an app")
        return window

    def observe(self, with_picture=True):
        """Looks at the active window, unless it is off limits."""
        for _ in range(8):  # for a moment after a window closes or Alt+Tab, there is no window to see
            window = self.system.active_window()
            if window and _has_area(window):
                break
            self.switch.sleep(0.25)
        window = self._visible_window()
        screen.wait_until_still(window.rect, self.switch)
        window = self._visible_window()  # it may have changed while waiting
        seen = Observation(window, self.eyes.read_controls(window))
        if sum(bool(c.name) for c in seen.controls) < ocr.FEW:  # this app hides its buttons, so read the picture
            words = self.words(window.rect, len(seen.controls) + 1)
            seen.controls = [*seen.controls, *words]
            log.info("ocr: read %s pieces of text", len(words))
        if with_picture:
            seen.image = screen.capture(window.rect)
        return seen

    def guide(self, action, seen):
        """Stops the model from sending the same thing twice, and points it to the fixed
        steps in chats.py when it tries to work in a chat by hand."""
        kind, who = action["action"], str(action.get("name") or "").strip().lower()
        text = str(action.get("text") or "").strip()
        in_chat = (seen and self.blocklist.is_chat(seen.window) and seen.window.process.lower() not in BROWSERS)
        by_hand = in_chat and kind == "type_text" and not _is_search(self.eyes.focused_box())
        if not AGAIN.search(self.goal):
            by_others = [what for _, what in self.sent_to]
            if (kind == "send_message" and ((who, text) in self.sent_to or text in self.sent and text not in by_others)
                    or by_hand and text in self.sent):
                raise Refused("This message was already sent, and it is not sent twice. If nothing else is left, use done")
        if by_hand and "by hand" not in self.doubted:
            self.doubted.add("by hand")
            raise Refused("To send a message, use send_message with name and text. Only type here yourself if the "
                          "owner wants the text written but not sent")
        if (in_chat and kind == "press_keys" and sends(action) and not self.draft and not self.attached
                and not SEND_IT.search(self.goal) and not _is_search(self.eyes.focused_box())):
            raise Refused("You have written nothing here, so enter could send old text from the box. To send a message, "
                          "use send_message with name and text")
        if in_chat and kind == "right_click":
            raise Refused("Right-clicking in a chat app can select or delete chats. To delete one message, use delete_message")
        if in_chat and kind in CLICKS:
            self.chat_clicks += 1
            if self.chat_clicks > MOST_CHAT_CLICKS:
                raise CannotDo("I couldn't find how to do that in this chat, so I stopped before clicking on anything "
                               "else. I can open chats, send messages and files, delete one message, and answer somebody for you.")
        target = seen.control(action.get("control_id")) if in_chat and kind in CLICKS else None
        if target and re.search(r"\battach\b", target.name, re.IGNORECASE) and "attach" not in self.doubted:
            self.doubted.add("attach")
            raise Refused("To send a file, use find_file and then send_file with name and file_id. It does the rest")

    def perform(self, action, seen):
        """Checks one action, then does it. Returns anything worth telling the model."""
        self.switch.check()
        validate(action, seen, self.apps)
        kind = action["action"]
        if kind in ("ask_user", "done"):
            return
        if kind == "wait":
            self.switch.sleep(action["seconds"])
            return
        if kind == "open_app":
            self._open_in_front(action["name"].lower())
            return "It is open and in front."
        if kind == "close_app":
            return self._close(action["name"].strip().lower())

        if kind in ("open_chat", "send_message", "delete_message"):
            window = self.chat_app()
            if kind == "delete_message":
                return chats.delete_message(self, window, action["name"].strip(), str(action.get("text") or "").strip(),
                                            bool(EVERYONE.search(self.goal)))
            if kind == "open_chat":
                return chats.open_chat(self, window, action["name"].strip())
            note = chats.send_message(self, window, action["name"].strip(), action["text"].strip())
            if "left the box" in note:
                self.sent_to.append((action["name"].strip().lower(), action["text"].strip()))
            return note
        if not seen or not seen.window:
            raise Refused("There is no window I can use")
        window = self._same_window(seen)
        if kind == "draw":
            target = seen.control(action.get("control_id"))
            if target:
                rect = target.rect
            else:
                x, y = to_pixels(action["x"], action["y"], window.rect)
                rect = (x - 40, y - 25, x + 40, y + 25)
            self.draw(rect, action.get("shape") or "circle", (action.get("text") or "")[:40])
            return
        target = seen.control(action.get("control_id")) if kind in CLICKS else None
        in_chat = self.blocklist.is_chat(window)
        if target and in_chat:
            self._meant(action, target)
            target = self._find_again(target, seen, window)
        box = self.eyes.focused_box() if in_chat else None
        if kind == "type_text" and _is_search(box) and "search" not in self.doubted:
            self.doubted.add("search")
            raise Refused("That is a search box, not the message box. Use open_chat or send_message to reach a person")
        approved = self._check_rules(action, window, target, box)
        self._same_window(seen)  # the confirm popup takes time, so look again

        if kind in CLICKS:
            self._click(kind, target.center if target else to_pixels(action["x"], action["y"], window.rect),
                        window, approved)
        elif kind == "type_text":
            self._type(action["text"], seen)
        elif kind == "press_keys":
            pyautogui.hotkey(*_key_list(action["keys"]))
        elif kind == "scroll":
            self._scroll(action["direction"], int(action["amount"]), window)
        if in_chat and approved and kind in (*CLICKS, "press_keys"):
            return self._after_sending(sends(action, target.name if target else ""), box)
        return ""

    def _after_sending(self, meant_to_send, before):
        """Checks that the message really left the box. The model must not guess this."""
        gone = None  # not known
        if before and before[1] and not _is_search(before):
            for _ in range(16):  # up to 4 seconds
                self.switch.sleep(0.25)
                now = self.eyes.focused_box()
                gone = None if now is None else now[1] != before[1]
                if gone:
                    break
        log.info("chat: meant to send: %s, message left the box: %s", meant_to_send, gone)
        if gone is False and meant_to_send:
            raise Refused("The message is still in the box, so it was not sent")
        if gone or (gone is None and meant_to_send):
            if gone and self.draft:
                self.sent.append(self.draft.strip())
            self.draft, self.attached = "", []
        if gone:
            return "The message left the box."
        return "I can't tell if it was sent. Check the picture before you say so." if meant_to_send else ""

    def _meant(self, action, target):
        """The model sometimes gives the number of the wrong control, such as a call
        button instead of a person. So it also has to say what it means to click."""
        wanted = action.get("target") or action.get("reason") or ""
        if is_own_chat(target.name) and re.search(r"\b(my|your|own|yourself|myself)\b", wanted, re.IGNORECASE):
            return
        if target.name and re.search(rf"\b(click|press|choose)( on)?( the)? ['\"]?{re.escape(target.name)}\b", wanted, re.I):
            return
        if target.name and target.kind != "Edit" and not shares_a_word(wanted, target.name) and not (
                _words(wanted) & _words(target.name) - {"chat", "chats", "the", "to", "a", "open", "click", "on", "and"}):
            log.info("chat: wrong control, so not clicked: %s", target.kind)
            raise Refused(f'Control {target.id} is {target.name!r}, not "{wanted[:80]}". Use the right number, or x and y')

    def chat_names(self, window):
        """What could be the name of the open chat. In a browser there is too much else at the top."""
        return [] if window.process.lower() in BROWSERS else [*self.eyes.names_at_top(window), window.title]

    def check_chat(self, window):
        """Returns a line about the open chat for the popup, and True if it is the one
        the owner asked for. The first time it is not, the model has to look again."""
        name, right = open_chat(self.chat_names(window), self.goal)
        right = right or bool(name) and name == self.opened
        log.info("chat: name found: %s, asked for: %s", bool(name), right)
        if right:
            return f"Open chat: {name}", True
        if not name:
            return "CHECK FIRST: I can't read which chat is open.", False
        if name not in self.doubted:
            self.doubted.add(name)
            raise Refused(f"The open chat looks like {name!r}, which is not in what the owner asked for. "
                          "Use open_chat with the right name. If this is the right one, try the same step again")
        return f'CHECK FIRST: the open chat is "{name}", which is not in what you asked for.', False

    def _find_again(self, target, seen, window):
        """Chat lists move while the model thinks, so check the item is still where it was."""
        def key(control):
            return control.kind, control.name

        x, y = target.center
        now = self.eyes.read_controls(window)
        same = [c for c in now if key(c) == key(target)]
        if same:
            return min(same, key=lambda c: math.dist(c.center, (x, y)))
        there = [c for c in now if c.rect[0] <= x < c.rect[2] and c.rect[1] <= y < c.rect[3]]
        if there and key(min(there, key=_area)) not in map(key, seen.controls):
            raise Refused("Something else is in that place now, so I need to look again")
        return target

    def send_file(self, path, who):
        """The whole way: opens the chat, asks, attaches and sends."""
        self.switch.check()
        if not path.is_file():
            raise Refused("That file is not there any more")
        if (who.lower(), str(path)) in self.sent_to and not AGAIN.search(self.goal):
            raise Refused("This file was already sent, and it is not sent twice. If nothing else is left, use done")
        note = chats.send_file(self, self.chat_app(), who, path)
        self.sent_to.append((who.lower(), str(path)))
        return note

    def paste_file(self, path, window):
        try:
            files.copy_file(path)
        except OSError as error:
            raise Refused(str(error)) from error
        self._same_window(Observation(window))
        pyautogui.hotkey("ctrl", "v")

    def attach(self, path, seen):
        """Pastes a file into the open chat. That only prepares it: sending it is a
        separate step, which the user has to approve."""
        self.switch.check()
        if not seen or not self.blocklist.is_chat(self._same_window(seen)):
            raise Refused("I only attach files in a chat, so open the chat first")
        if not path.is_file():
            raise Refused("That file is not there any more")
        window = self._same_window(seen)
        chat, right = self.check_chat(window)
        if not right and not self.confirm(f"I want to attach a file here.\n\n{chat}\n\nFile: {path}\n\nGo ahead?",
                                           window, aloud=True):
            raise Declined("You said no")
        self.paste_file(path, seen.window)
        self.attached.append(str(path))

    def open_app(self, name, *arguments):
        path = os.path.expandvars(self.apps[name.lower()])
        if arguments:
            subprocess.Popen([path, *arguments])
        else:
            os.startfile(path)

    def _open_in_front(self, name):
        """Opens an app and waits until it is the active window.

        Windows often opens it behind the others, or adds a tab to a window that
        was already open, so look for both and bring it forward.
        """
        path = self.apps[name].lower()

        def belongs(window):
            process = window.process.lower()
            return (process == os.path.basename(path) or name in window.title.lower()
                    or (path.startswith("http") and process in BROWSERS))

        if (any(app in name for app in self.one_window)
                and not re.search(rf"\b(new|another|second) (window|copy|{re.escape(name)})\b", self.goal, re.IGNORECASE)):
            now = self.system.active_window()
            already = now if now and belongs(now) else next(filter(belongs, self.system.open_windows()), None)
            if already:
                if already is not now and not self.system.focus(already):
                    raise Refused(f"{name} did not come to the front")
                self.switch.sleep(0.7)  # it still has to draw itself
                return
        self.open_in_front(lambda: self.open_app(name), belongs, name)

    def open_in_front(self, start, belongs, name):
        """Starts something and waits until a window that belongs to it is the active one."""
        old = {window.hwnd for window in self.system.open_windows()}
        start()
        for turn in range(60):  # up to 15 seconds, because big apps are slow
            self.switch.sleep(0.25)
            current = self.system.open_windows()
            new = [window for window in current if window.hwnd not in old]
            # A new window should be the app, but another program may open one at the same moment.
            choice = next(filter(belongs, new), None) or (new[0] if new and turn >= 8 else None)
            if not choice and turn >= 4:
                choice = next(filter(belongs, current), None)
            if not choice:
                continue
            now = self.system.active_window()
            if (now and now.hwnd == choice.hwnd) or self.system.focus(choice):
                self.switch.sleep(0.7)  # it still has to draw itself
                return
        raise Refused(f"{name} did not come to the front")

    def open_apps(self):
        """The names of the apps that have a window, without window titles."""
        return sorted({app_name(w) for w in self.system.open_windows()})

    def chat_app(self):
        """The window of the chat app the owner means. Opens it if it is not in front."""
        goal = self.goal.lower()
        named = next((n for n in CHAT_APPS if re.search(rf"\b{n}\b", goal)), None)
        window = self.system.active_window()
        if (window and not self.blocklist.reason(window) and self.blocklist.is_chat(window)
                and window.process.lower() not in BROWSERS and (not named or named in app_name(window))):
            return window
        app = next((a for a in sorted(self.apps, key=len) if (named or CHAT_APPS[0]) in a), None)
        if not app:
            raise CannotDo(f"I can't find {(named or CHAT_APPS[0]).capitalize()} on this PC. Nothing was sent.")
        self._open_in_front(app)
        window = self._allowed_window()
        if not self.blocklist.is_chat(window) or window.process.lower() in BROWSERS:
            raise Refused(f"{app} did not come to the front")
        screen.wait_until_still(window.rect, self.switch)
        return self._allowed_window()

    def _close(self, name):
        """Closes every window of an app after asking, and checks that they are gone."""
        matching = [w for w in self.system.open_windows() if is_app(w, name)]
        wanted = [w for w in matching if not self.blocklist.reason(w)]
        if not wanted:
            if matching:
                raise Refused(f"{name} is off limits, so the owner has to close it")
            raise Refused(f"No window of {name} is open. Apps with a window: {', '.join(self.open_apps()) or 'none'}")
        titles = "\n".join(f"- {w.title[:70] or w.process}" for w in wanted[:8])
        more = f"\n- and {len(wanted) - 8} more" if len(wanted) > 8 else ""
        self.switch.check()
        if not self.ask(f"I want to close:\n\n{titles}{more}\n\nGo ahead?"):
            self.switch.check()
            raise Declined("You said no")
        self.switch.check()
        for window in wanted:
            self.system.close(window)
        ids, left = {w.hwnd for w in wanted}, wanted
        for _ in range(32):  # up to 8 seconds
            self.switch.sleep(0.25)
            left = [w for w in self.system.open_windows() if w.hwnd in ids]
            if not left:
                break
        log.info("close: %s of %s windows closed", len(wanted) - len(left), len(wanted))
        if left:
            self.system.focus(left[0])
            raise Refused(f"{len(left)} window of {name} is still open. It may be asking about unsaved work")
        return "Checked: it is closed."

    def _same_window(self, seen):
        window = self._allowed_window()
        if window.hwnd != seen.window.hwnd or window.rect != seen.window.rect:
            raise Refused("The window changed, so I need to look again")
        return window

    def _check_rules(self, action, window, target, box=None):
        """Refuses, asks or allows. Returns True if the user was asked and said yes."""
        name, in_chat = target.name if target else "", self.blocklist.is_chat(window)
        verdict = review(action, name, in_chat)
        if action["action"] in CLICKS and not target:
            # A bare position says nothing about what is there, so look it up.
            x, y = to_pixels(action["x"], action["y"], window.rect)
            under = [c for c in self.eyes.read_controls(window)
                     if c.rect[0] <= x < c.rect[2] and c.rect[1] <= y < c.rect[3]]
            risky = next((c for c in under if review(action, c.name) == "ask"), None)
            if risky or any(c.name for c in under):
                name = (risky or next(c for c in under if c.name)).name
                verdict = review(action, name, in_chat)
                target = risky or next(c for c in under if c.name)
            elif in_chat and 40 < action["x"] < 200 and not self.draft and not self.attached:
                # That strip is the list of chats, left of any call buttons, and there is nothing of ours to send.
                verdict = review(action, "chat list")
        elif action["action"] in CLICKS and in_chat:
            # A small button, such as a "clear" cross, can sit on top of a bigger item.
            x, y = target.center
            on_top = next((c for c in self.eyes.read_controls(window)
                           if c.rect[0] <= x < c.rect[2] and c.rect[1] <= y < c.rect[3]
                           and _area(c) < _area(target) and c.name and review(action, c.name, in_chat) != "allow"), None)
            if on_top and verdict == "allow":
                name = on_top.name
                verdict = review(action, name, in_chat)
        if verdict == "ask" and action.get("risk", "low") == "low" and is_calculator_clear(window, name):
            verdict = "allow"
        if (action["action"] in CLICKS and is_settings(window) and verdict == "allow"
                and (not target or target.kind not in HARMLESS_IN_SETTINGS)):
            verdict = "ask"
        if action["action"] == "type_text":
            password = self.eyes.typing_into_password()
            if password:
                raise Refused("I never type into password boxes")
            if password is None and verdict == "allow":
                verdict = "ask"
        chat = ""
        if in_chat and verdict != "refuse" and not _is_search(box) and (
                action["action"] == "type_text" or sends(action, name) or (verdict == "ask" and (self.draft or self.attached))):
            chat, right = self.check_chat(window)
            if not right:
                verdict = "ask"
        if verdict == "refuse":
            raise Refused("My safety rules don't allow that")
        if verdict == "ask":
            message = self.draft if in_chat else ""
            if box and box[1] and not _is_search(box):
                message = box[1]  # what is really in the box, not what we think we typed
            if not self.confirm(describe(action, name, window, message, self.attached, in_chat, chat), window,
                                aloud=in_chat and sends(action, name)):
                raise Declined("You said no")
            return True
        return False

    def confirm(self, question, window, aloud=False):
        """Shows the popup, then goes back to the window. Returns True for Yes.
        aloud means that a plain spoken yes is enough. The other questions want more words."""
        answer = (aloud and self.ask_aloud or self.ask)(question)
        log.info("asked first: %s", "yes" if answer else "no")
        self.switch.check()
        if answer:
            self.system.focus(window)
            self.switch.sleep(0.3)
        return answer

    def _wait_for_mouse(self):
        """The user may still be moving the mouse after answering a popup."""
        last, still = pyautogui.position(), 0
        for _ in range(30):  # up to 3 seconds
            self.switch.sleep(0.1)
            now = pyautogui.position()
            still, last = (still + 1 if now == last else 0), now
            if still >= 3:
                return

    def _click(self, kind, point, window, approved=False):
        owner = self.system.pid_at(*point)
        if owner == os.getpid() != window.pid:
            self.move_banner()  # our own pop-up is in the way
            self.switch.sleep(0.4)
            owner = self.system.pid_at(*point)
        if owner != window.pid:
            log.info("covered at %s,%s by %s", *point, "Backflip" if owner == os.getpid() else "another program")
            raise Refused("Another window is covering that spot")
        self._wait_for_mouse()
        start = pyautogui.position()
        # Right after a popup the user's hand is still on the mouse, so jump instead of gliding.
        steps = 1 if approved else 20
        move_mouse(((start[0] + (point[0] - start[0]) * i / steps,
                     start[1] + (point[1] - start[1]) * i / steps) for i in range(steps + 1)), self.switch)
        if math.dist(pyautogui.position(), point) > 5:
            raise Refused("The mouse was moved away, so I did not click")
        button = mouse.Button.right if kind == "right_click" else mouse.Button.left
        for _ in range(2 if kind == "double_click" else 1):
            self.switch.sleep(0.05)
            self._mouse.press(button)
            time.sleep(0.06)  # Roblox Studio misses a click that is too short
            self._mouse.release(button)

    def _type(self, text, seen):
        in_chat = self.blocklist.is_chat(seen.window)
        self._type_letters(text, seen, in_chat)
        if in_chat and not _is_search(self.eyes.focused_box()):
            self.draft += text

    def _type_letters(self, text, seen, in_chat):
        for i, letter in enumerate(text):
            if i % 10 == 0:
                self._same_window(seen)  # never keep typing into a different window
            if letter == "\n" and in_chat:  # Enter alone would send the message
                with self._keyboard.pressed(keyboard.Key.shift):
                    self._keyboard.tap(keyboard.Key.enter)
            else:
                self._keyboard.type(letter)
            self.switch.sleep(0.01)

    def _scroll(self, direction, amount, window):
        x, y = pyautogui.position()
        left, top, right, bottom = window.rect
        if not (left <= x < right and top <= y < bottom):
            pyautogui.moveTo((left + right) // 2, (top + bottom) // 2)
        dx, dy = {"up": (0, 1), "down": (0, -1), "left": (-1, 0), "right": (1, 0)}[direction]
        for _ in range(amount):
            self._mouse.scroll(dx, dy)
            self.switch.sleep(0.03)


def describe(action, target, window, draft="", attached=(), in_chat=False, chat=""):
    """The question shown in the confirm popup."""
    kind = action["action"]
    if kind in CLICKS:
        what = f'{kind.replace("_", " ")} "{target or "this spot"}"'
    elif kind == "type_text":
        text = action["text"]
        what = f'type "{text if len(text) < 300 else text[:300] + "..."}"'
    elif kind == "press_keys":
        what = f'press {"+".join(_key_list(action["keys"]))}'
    else:
        what = kind.replace("_", " ")
    lines = [f"In {window.title[:60] or window.process}, I want to {what}."]
    if chat:
        lines.append(chat)
    if action.get("reason"):
        lines.append(f"Why: {action['reason'][:200]}")
    if draft:
        lines.append(f'Message: "{draft if len(draft) < 400 else draft[:400] + "..."}"')
    lines += [f"File: {path}" for path in attached]
    if kind == "type_text" and in_chat:
        lines.append("This only types it. I will ask again before I send it.")
    return "\n\n".join([*lines, "Go ahead?"])

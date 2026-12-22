"""Mouse and keyboard. Every action is checked here before it happens."""
import math
import os
import subprocess
from collections import deque
from dataclasses import dataclass, field

import pyautogui
from pynput import keyboard, mouse

from . import controls, files, screen, windows
from .safety import HARMLESS_IN_SETTINGS, Stopped, is_settings, review

pyautogui.FAILSAFE = True  # moving the mouse to a screen corner stops the agent
pyautogui.PAUSE = 0
GRAB_PIXELS = 40
CLICKS = ("click", "double_click", "right_click")
BROWSERS = ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe")
SHAPES = ("circle", "box", "arrow")


class BadAction(Exception):
    """The action is not on the list, or is missing something."""


class Refused(Exception):
    """The safety rules or the user said no."""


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
    elif kind == "find_file":
        need(isinstance(action.get("name"), str) and action["name"].strip(), "name is missing")
    elif kind == "attach_file":
        need(isinstance(action.get("file_id"), int), "file_id is missing. Use find_file first")
    elif kind in ("look_up", "study"):
        need(isinstance(action.get("query"), str) and action["query"].strip(), "query is missing")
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
                    switch.stop("you moved the mouse")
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


class Hands:
    def __init__(self, switch, blocklist, ask, apps, system=windows, eyes=controls,
                 draw=lambda rect, shape, text: None):
        self.switch, self.blocklist, self.ask = switch, blocklist, ask
        self.apps = {name.lower(): path for name, path in apps.items()}
        self.system, self.eyes, self.draw = system, eyes, draw
        self.draft, self.attached = "", []  # what the agent has put in a chat but not sent
        self._keyboard, self._mouse = keyboard.Controller(), mouse.Controller()

    def _allowed_window(self):
        window = self.system.active_window()
        reason = self.blocklist.reason(window)
        if reason:
            raise Refused(f"I can't work in this window: {reason}")
        return window

    def observe(self, with_picture=True):
        """Looks at the active window, unless it is off limits."""
        for _ in range(8):  # for a moment after a window closes, no window is active
            if self.system.active_window():
                break
            self.switch.sleep(0.25)
        window = self._allowed_window()
        screen.wait_until_still(window.rect, self.switch)
        window = self._allowed_window()  # it may have changed while waiting
        seen = Observation(window, self.eyes.read_controls(window))
        if with_picture:
            seen.image = screen.capture(window.rect)
        return seen

    def perform(self, action, seen):
        """Checks one action, then does it."""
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
            return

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
        sending = self._check_rules(action, window, target) and self.blocklist.is_chat(window)
        self._same_window(seen)  # the confirm popup takes time, so look again

        if kind in CLICKS:
            self._click(kind, target.center if target else to_pixels(action["x"], action["y"], window.rect),
                        window)
        elif kind == "type_text":
            self._type(action["text"], seen)
        elif kind == "press_keys":
            pyautogui.hotkey(*_key_list(action["keys"]))
        elif kind == "scroll":
            self._scroll(action["direction"], int(action["amount"]), window)
        if sending:
            self.draft, self.attached = "", []

    def attach(self, path, seen):
        """Pastes a file into the open chat. That only prepares it: sending it is a
        separate step, which the user has to approve."""
        self.switch.check()
        if not seen or not self.blocklist.is_chat(self._same_window(seen)):
            raise Refused("I only attach files in a chat, so open the chat first")
        if not path.is_file():
            raise Refused("That file is not there any more")
        try:
            files.copy_file(path)
        except OSError as error:
            raise Refused(str(error)) from error
        self._same_window(seen)
        pyautogui.hotkey("ctrl", "v")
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
        old = {window.hwnd for window in self.system.open_windows()}
        self.open_app(name)
        path = self.apps[name].lower()

        def belongs(window):
            process = window.process.lower()
            return (process == os.path.basename(path) or name in window.title.lower()
                    or (path.startswith("http") and process in BROWSERS))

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

    def _same_window(self, seen):
        window = self._allowed_window()
        if window.hwnd != seen.window.hwnd or window.rect != seen.window.rect:
            raise Refused("The window changed, so I need to look again")
        return window

    def _check_rules(self, action, window, target):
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
            elif in_chat and action["x"] < 400 and not self.draft and not self.attached:
                # The left side is the list of chats, and there is nothing of ours to send.
                verdict = review(action, "chat list")
        if (action["action"] in CLICKS and is_settings(window) and verdict == "allow"
                and (not target or target.kind not in HARMLESS_IN_SETTINGS)):
            verdict = "ask"
        if action["action"] == "type_text":
            password = self.eyes.typing_into_password()
            if password:
                raise Refused("I never type into password boxes")
            if password is None and verdict == "allow":
                verdict = "ask"
        if verdict == "refuse":
            raise Refused("My safety rules don't allow that")
        if verdict == "ask":
            if not self.ask(describe(action, name, window, self.draft if in_chat else "", self.attached)):
                self.switch.check()
                raise Declined("You said no")
            self.system.focus(window)
            self.switch.sleep(0.3)
            return True
        return False

    def _click(self, kind, point, window):
        if self.system.pid_at(*point) != window.pid:
            raise Refused("Another window is covering that spot")
        start = pyautogui.position()
        steps = 20
        move_mouse(((start[0] + (point[0] - start[0]) * i / steps,
                     start[1] + (point[1] - start[1]) * i / steps) for i in range(steps + 1)), self.switch)
        button = mouse.Button.right if kind == "right_click" else mouse.Button.left
        self._mouse.click(button, 2 if kind == "double_click" else 1)

    def _type(self, text, seen):
        in_chat = self.blocklist.is_chat(seen.window)
        for i, letter in enumerate(text):
            if i % 10 == 0:
                self._same_window(seen)  # never keep typing into a different window
            if letter == "\n" and in_chat:  # Enter alone would send the message
                with self._keyboard.pressed(keyboard.Key.shift):
                    self._keyboard.tap(keyboard.Key.enter)
            else:
                self._keyboard.type(letter)
            self.switch.sleep(0.01)
        if in_chat:
            self.draft += text

    def _scroll(self, direction, amount, window):
        x, y = pyautogui.position()
        left, top, right, bottom = window.rect
        if not (left <= x < right and top <= y < bottom):
            pyautogui.moveTo((left + right) // 2, (top + bottom) // 2)
        dx, dy = {"up": (0, 1), "down": (0, -1), "left": (-1, 0), "right": (1, 0)}[direction]
        for _ in range(amount):
            self._mouse.scroll(dx, dy)
            self.switch.sleep(0.03)


def describe(action, target, window, draft="", attached=()):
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
    if action.get("reason"):
        lines.append(f"Why: {action['reason'][:200]}")
    if draft:
        lines.append(f'Message: "{draft if len(draft) < 400 else draft[:400] + "..."}"')
    lines += [f"File: {path}" for path in attached]
    return "\n\n".join([*lines, "Go ahead?"])

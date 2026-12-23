"""Reads the names and positions of buttons and fields from Windows."""
import logging
import re
import time
from collections import deque
from dataclasses import dataclass

from . import windows

USEFUL = {
    "ButtonControl", "CheckBoxControl", "ComboBoxControl", "DataItemControl", "DocumentControl", "EditControl",
    "HyperlinkControl", "ListItemControl", "MenuItemControl", "RadioButtonControl",
    "SliderControl", "SplitButtonControl", "TabItemControl", "TreeItemControl",
}
MAX_CONTROLS, MAX_SECONDS = 150, 3
log = logging.getLogger("backflip")


@dataclass(frozen=True)
class Control:
    id: int
    kind: str
    name: str
    rect: tuple
    is_password: bool = False
    has_text: bool = False  # only known for text boxes and documents

    @property
    def center(self):
        left, top, right, bottom = self.rect
        return (left + right) // 2, (top + bottom) // 2


def _inside(rect, outer):
    x, y = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    return outer[0] <= x < outer[2] and outer[1] <= y < outer[3]


def _has_text(auto, item):
    try:
        pattern = item.GetPattern(auto.PatternId.TextPattern)
        return bool(pattern and pattern.DocumentRange.GetText(20).strip())
    except Exception:
        return False


def read_controls(window):
    """Lists what can be clicked or typed in. Stops at a count and time limit,
    because big web pages can hold thousands of items."""
    import uiautomation as auto

    found, deadline = [], time.monotonic() + MAX_SECONDS
    with auto.UIAutomationInitializerInThread():
        popups = windows.popups_of(window)
        waiting = deque((auto.ControlFromHandle(h), h != window.hwnd) for h in [*popups, window.hwnd])
        while waiting and len(found) < MAX_CONTROLS and time.monotonic() < deadline:
            item, in_popup = waiting.popleft()
            if not item:
                continue
            try:
                kind = item.ControlTypeName
                if kind in USEFUL and item.IsEnabled and not item.IsOffscreen:
                    r = item.BoundingRectangle
                    rect = (r.left, r.top, r.right, r.bottom)
                    if rect[2] > rect[0] and rect[3] > rect[1] and (in_popup or _inside(rect, window.rect)):
                        found.append(Control(len(found) + 1, kind.removesuffix("Control"),
                                             (item.Name or "")[:80], rect, bool(item.IsPassword),
                                             kind in ("DocumentControl", "EditControl")
                                             and not item.IsPassword and _has_text(auto, item)))
                waiting.extend((child, in_popup) for child in item.GetChildren())
            except Exception:  # items can vanish while they are being read
                continue
    return found


def typing_into_password():
    """True or False, or None if Windows will not say."""
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        try:
            item = auto.GetFocusedControl()
            return bool(item.IsPassword) if item else None
        except Exception:
            return None


def _text_of(auto, item):
    """What is written in a text box. Chat apps do not all offer the same way to read it."""
    for name, read in (("TextPattern", lambda p: p.DocumentRange.GetText(5000)), ("ValuePattern", lambda p: p.Value)):
        try:
            pattern = item.GetPattern(getattr(auto.PatternId, name))
            if pattern:
                return read(pattern) or ""
        except Exception:
            continue
    words, waiting = [], deque([(item, 0)])
    while waiting:
        part, depth = waiting.popleft()
        if part.ControlTypeName == "TextControl" and part.Name:
            words.append(part.Name)
        if depth < 4:
            waiting.extend((child, depth + 1) for child in part.GetChildren())
    return "\n".join(words)


def _focused_inside(auto):
    """WhatsApp only says that its whole page has the focus, so look for the text box in it."""
    waiting, deadline = deque([auto.GetForegroundControl()]), time.monotonic() + 1.5
    while waiting and time.monotonic() < deadline:
        item = waiting.popleft()
        try:
            if item.ControlTypeName == "EditControl" and item.HasKeyboardFocus:
                return item
            waiting.extend(item.GetChildren())
        except Exception:  # items can vanish while they are being read
            continue
    return None


def focused_box():
    """The name, text and place of the text box being typed in, or None if Windows will not say."""
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        try:
            item = auto.GetFocusedControl()
            if item and item.ControlTypeName in ("PaneControl", "DocumentControl", "WindowControl"):
                item = _focused_inside(auto) or item
            if not item or item.IsPassword:
                return None
            kind, name = item.ControlTypeName, item.Name or ""
            if kind != "EditControl" and not (kind in ("GroupControl", "CustomControl", "ComboBoxControl")
                                              and re.search(r"message|search", name, re.IGNORECASE)):
                log.info("focus: on a %s, not a text box", kind)
                return None
            r = item.BoundingRectangle
            return name, _text_of(auto, item).strip(), (r.left, r.top, r.right, r.bottom)
        except Exception as error:
            log.info("focus: could not read it: %s", type(error).__name__)
            return None


def named_items(window, area):
    """Everything with a name in one part of the window, also plain text. area is
    left, top, right, bottom, each from 0 to 1."""
    import uiautomation as auto

    left, top, right, bottom = window.rect
    width, height = right - left, bottom - top
    x1, y1, x2, y2 = left + width * area[0], top + height * area[1], left + width * area[2], top + height * area[3]
    found, deadline = [], time.monotonic() + MAX_SECONDS
    with auto.UIAutomationInitializerInThread():
        waiting = deque([auto.ControlFromHandle(window.hwnd)])
        while waiting and time.monotonic() < deadline:
            item = waiting.popleft()
            try:
                r = item.BoundingRectangle
                rect = (r.left, r.top, r.right, r.bottom)
                has_size = r.right > r.left and r.bottom > r.top
                if has_size and (r.top > y2 or r.bottom < y1 or r.left > x2 or r.right < x1):
                    continue  # nothing inside it can be in this part
                x, y = (r.left + r.right) / 2, (r.top + r.bottom) / 2
                if item.Name and has_size and x1 <= x <= x2 and y1 <= y <= y2 and not item.IsOffscreen:
                    found.append(Control(len(found) + 1, item.ControlTypeName.removesuffix("Control"),
                                         item.Name[:80], rect, bool(item.IsPassword)))
                waiting.extend(item.GetChildren())
            except Exception:  # items can vanish while they are being read
                continue
    return found


def names_at_top(window):
    """What is written along the top of the window, right of any side list. In a
    chat app that is where the name of the open chat is."""
    return [c.name for c in named_items(window, (0.26, 0, 1, 0.12))
            if c.kind in ("Text", "Button", "Header", "Group", "Hyperlink", "Image", "Custom")]


def read_text(window):
    """The text in the window's main text box. Only the practice run uses this."""
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        waiting = deque([auto.ControlFromHandle(window.hwnd)])
        while waiting:
            item = waiting.popleft()
            if item.ControlTypeName in ("DocumentControl", "EditControl") and not item.IsOffscreen:
                pattern = item.GetPattern(auto.PatternId.TextPattern)
                if pattern:
                    return pattern.DocumentRange.GetText(-1)
            waiting.extend(item.GetChildren())
    return ""

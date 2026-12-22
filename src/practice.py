"""A fixed Notepad routine that tests eyes and hands without any AI."""
import logging
import time

from . import controls, windows
from .config import ROOT

LINE = "Backflip typed this line."
log = logging.getLogger("backflip")


def run(hands, say):
    def step(name, ok):
        say(f"{'✓' if ok else '✗'} {name}")
        log.info("practice: %s: %s", "ok" if ok else "FAILED", name)
        results.append(ok)

    results = []
    # A fresh file of its own, so that notes already open in Notepad are never touched.
    path = ROOT / "logs" / f"practice-{time.strftime('%H%M%S')}.txt"
    path.write_text("", encoding="utf-8")
    hands.open_app("notepad", str(path))
    if not _wait_for(path.stem, hands.switch):
        step("Open Notepad", False)
        say("Notepad did not come to the front. Close other windows and try again.")
        return
    step("Open Notepad", True)

    seen = hands.observe()
    left, top, right, bottom = seen.window.rect
    log.info("practice: window %sx%s at %s,%s, picture %s, %s controls", right - left, bottom - top,
             left, top, seen.image.size, len(seen.controls))
    step(f"Take a picture and find {len(seen.controls)} controls", bool(seen.controls))
    page = next((c for c in seen.controls if c.kind in ("Document", "Edit")), None)
    step("Find the page to type on", page is not None)
    if not page:
        return

    hands.perform({"action": "click", "control_id": page.id}, seen)
    hands.perform({"action": "type_text", "text": LINE}, seen)
    hands.switch.sleep(0.5)
    step("Click the page and type a line", controls.read_text(seen.window).strip() == LINE)

    for use_position in (False, True):
        seen = hands.observe()
        menu = next((c for c in seen.controls if c.kind == "MenuItem" and c.name.startswith("File")), None)
        how = "by position" if use_position else "by name"
        if not menu:
            step(f"Open the File menu {how}", False)
            continue
        target = {"control_id": menu.id}
        if use_position:
            x, y = menu.center
            left, top, right, bottom = seen.window.rect
            target = {"x": (x - left) / (right - left) * 1000, "y": (y - top) / (bottom - top) * 1000}
        hands.perform({"action": "click", **target}, seen)
        before = {c.name for c in seen.controls}
        opened = hands.observe(with_picture=False)
        new = [c for c in opened.controls if c.kind == "MenuItem" and c.name not in before]
        step(f"Open the File menu {how}", len(new) >= 3)
        hands.perform({"action": "press_keys", "keys": "esc"}, opened)
        hands.switch.sleep(0.5)

    seen = hands.observe(with_picture=False)
    page = next((c for c in seen.controls if c.kind in ("Document", "Edit")), None)
    if page:
        for action in ("double_click", "right_click"):
            hands.perform({"action": action, "control_id": page.id}, seen)
            hands.switch.sleep(0.5)
        hands.perform({"action": "press_keys", "keys": "esc"}, hands.observe(with_picture=False))
        hands.perform({"action": "scroll", "direction": "down", "amount": 3}, hands.observe(with_picture=False))
        step("Run double-click, right-click and scroll without errors", True)

    say(f"{sum(results)} of {len(results)} checks passed. You can close {path.name} without saving.")


def _wait_for(title, switch, seconds=10):
    for _ in range(int(seconds / 0.25)):
        switch.sleep(0.25)
        window = windows.active_window()
        if window and title.lower() in window.title.lower() and window.process.lower() == "notepad.exe":
            return True
    return False

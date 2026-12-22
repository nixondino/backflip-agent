"""Takes pictures of one window. Pictures stay in memory and are never saved."""
import mss
from PIL import Image, ImageChops, ImageStat


def capture(rect, max_side=1024):
    """Returns a picture of this part of the screen, shrunk to save tokens."""
    left, top, right, bottom = rect
    if right <= left or bottom <= top:
        raise ValueError("The window has no visible area")
    with mss.MSS() as grabber:
        shot = grabber.grab({"left": left, "top": top, "width": right - left, "height": bottom - top})
    image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    image.thumbnail((max_side, max_side))
    return image


def wait_until_still(rect, switch, timeout=3):
    """Waits until the window stops changing. A blinking cursor does not count."""
    before = capture(rect, 160)
    for _ in range(int(timeout / 0.25)):
        switch.sleep(0.25)
        now = capture(rect, 160)
        if now.size == before.size and ImageStat.Stat(
                ImageChops.difference(before, now).convert("L")).mean[0] < 0.5:
            return
        before = now

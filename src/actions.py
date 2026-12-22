"""Mouse and keyboard. Phase 1 has only the mouse test."""
import math

import pyautogui

from .safety import Stopped

pyautogui.FAILSAFE = True  # moving the mouse to a screen corner stops the agent
pyautogui.PAUSE = 0
GRAB_PIXELS = 10


def circle_mouse(switch, seconds=20, step=0.01):
    """Moves the mouse in a circle so that stopping can be tested.

    The mouse moves all the time here, so the user could never push it as far
    as a corner. Any sudden push by the user therefore stops it too.
    """
    width, height = pyautogui.size()
    radius = min(width, height) / 5
    last = None
    try:
        for i in range(int(seconds / step)):
            switch.check()
            now = pyautogui.position()
            if last and math.dist(now, last) > GRAB_PIXELS:
                switch.stop()
                raise Stopped()
            angle = i * step * 2
            last = (round(width / 2 + radius * math.cos(angle)),
                    round(height / 2 + radius * math.sin(angle)))
            pyautogui.moveTo(*last)
            switch.sleep(step)
    except pyautogui.FailSafeException:
        switch.stop()
        raise Stopped() from None

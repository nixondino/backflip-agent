"""Drives the real window, hotkey and mouse. Do not touch the mouse while it runs."""
import threading
import time

import pytest

pyautogui = pytest.importorskip("pyautogui", exc_type=Exception)
from pynput import mouse
from pynput.keyboard import Controller, Key

from src.main import Backflip


@pytest.fixture(scope="module")
def backflip():
    b = Backflip()
    b.hotkey.start()
    b.hotkey.wait()
    yield b
    b.hotkey.stop()
    b.app.close()


def pump(b, until, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        b.app.root.update()
        if until():
            return True
        time.sleep(0.005)
    return False


def press_stop_key():
    keys = Controller()
    with keys.pressed(Key.ctrl), keys.pressed(Key.alt):
        keys.press("q")
        keys.release("q")


def test_every_button_fits(backflip):
    root = backflip.app.root
    root.update()
    assert root.winfo_width() >= root.winfo_reqwidth()
    assert root.winfo_height() >= root.winfo_reqheight()


def test_stop_key_halts_the_mouse(backflip):
    where = backflip.app.root.winfo_pointerxy  # pyautogui is not safe from two threads on Linux
    start = where()
    backflip.on_test("stop")
    assert pump(backflip, lambda: where() != start)
    assert pump(backflip, lambda: backflip.app.banner.winfo_viewable())
    pressed = time.monotonic()
    press_stop_key()
    backflip.worker.join(2)  # the window is not updating here, and it must still stop
    took = time.monotonic() - pressed
    assert not backflip.worker.is_alive()
    assert took < 0.3
    resting = where()
    time.sleep(0.2)
    assert where() == resting
    assert pump(backflip, lambda: not backflip.app.banner.winfo_viewable())


@pytest.mark.parametrize("spot", [(0, 0), (300, 300)], ids=["corner", "sudden push"])
def test_moving_the_mouse_by_hand_stops_it(backflip, spot):
    mouse.Controller().position = (600, 400)  # not a corner, which would stop it straight away
    backflip.on_test("stop")
    time.sleep(0.3)
    assert backflip.worker.is_alive()
    mouse.Controller().position = spot
    backflip.worker.join(1)
    assert not backflip.worker.is_alive()


@pytest.mark.parametrize("how,expected", [("yes", True), ("close", False), ("stop", False), ("timeout", False)])
def test_confirm(backflip, how, expected):
    app, result = backflip.app, []
    app.confirm_timeout = 0.3 if how == "timeout" else 30
    thread = threading.Thread(target=lambda: result.append(app.ask("Delete it?")))
    thread.start()
    assert pump(backflip, lambda: app._confirm)
    if how == "yes":
        app._confirm[1](True)
    elif how == "close":
        app._confirm[1](False)
    elif how == "stop":
        press_stop_key()
    assert pump(backflip, lambda: result)
    assert result == [expected]
    assert pump(backflip, lambda: app._confirm is None)

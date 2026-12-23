"""Drives the real window, hotkey and mouse. Do not touch the mouse while it runs."""
import importlib
import sys
import threading
import time
from pathlib import Path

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


def test_popup_can_move_to_the_other_end(backflip):
    app = backflip.app
    app.set_active("Working")
    assert pump(backflip, lambda: app.banner.winfo_viewable() and app.banner.winfo_rooty() < 100)
    app.move_banner()
    assert pump(backflip, lambda: app.banner.winfo_rooty() > app.root.winfo_screenheight() / 2)
    app.set_active("Still working")  # it stays there until the task ends
    app.set_active(None)
    app.set_active("Next")
    assert pump(backflip, lambda: app.banner.winfo_viewable() and app.banner.winfo_rooty() < 100)
    app.set_active(None)
    assert pump(backflip, lambda: not app.banner.winfo_viewable())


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
    assert "mouse" in backflip.switch.reason


def test_a_small_bump_does_not_stop_it(backflip):
    mouse.Controller().position = (600, 400)
    backflip.on_test("stop")
    time.sleep(0.3)
    for _ in range(3):
        mouse.Controller().move(20, 0)
        time.sleep(0.15)
    assert backflip.worker.is_alive()
    backflip.stop()
    backflip.worker.join(1)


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


def test_typed_answer(backflip):
    app, result = backflip.app, []
    threading.Thread(target=lambda: result.append(app.ask_text("Which colour?")), daemon=True).start()
    assert pump(backflip, lambda: app._confirm)
    popup = app._confirm[0]
    entry = next(w for w in popup.winfo_children() if w.winfo_class() == "Entry")
    entry.insert(0, "blue")
    entry.focus_force()
    entry.event_generate("<Return>")
    assert pump(backflip, lambda: result)
    assert result == ["blue"]


def test_command_reaches_the_ai_and_shows_the_result(backflip, monkeypatch):
    from src import actions

    class AI:
        def decide(self, system, text, image, schema, switch, picture_optional=False, hard=False):
            assert "say hello" in text
            return {"reason": "ok", "action": "done", "summary": "Hello there", "risk": "low"}

    monkeypatch.setattr(actions.Hands, "observe", lambda self: (_ for _ in ()).throw(actions.Refused("x")))
    backflip.provider = AI()
    backflip.on_command("say hello")
    shown = lambda: "Backflip: Hello there" in backflip.app.output.get("1.0", "end")
    assert pump(backflip, shown, 10)
    assert pump(backflip, lambda: backflip.app.root.state() == "normal")


def test_drawing_is_not_covered_by_our_window(backflip, monkeypatch):
    from src import actions, windows
    seen = actions.Observation(windows.WindowInfo("Note", "notepad.exe", 1, 5, (0, 0, 500, 500)))
    monkeypatch.setattr(actions.Hands, "observe", lambda self: seen)
    monkeypatch.setattr(actions.Hands, "_same_window", lambda self, seen: seen.window)

    class AI:
        steps = [{"action": "draw", "x": 500, "y": 500, "shape": "circle", "text": "Here"},
                 {"action": "done", "summary": "It is the round one"},
                 {"done": True, "why": "It was marked"}]

        def decide(self, *args, **kwargs):
            return {"reason": "ok", "risk": "low", **self.steps.pop(0)}

    backflip.provider = AI()
    back = []
    monkeypatch.setattr(backflip.app, "bring_back", lambda: back.append(1))
    backflip.on_command("where is it")
    assert pump(backflip, lambda: backflip.app.card.window, 10)
    assert pump(backflip, lambda: not backflip.worker.is_alive())
    assert not back


@pytest.mark.parametrize("frozen", [True, False])
def test_settings_stay_beside_the_program(monkeypatch, tmp_path, frozen):
    from src import config
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Backflip.exe"))
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    try:
        root = importlib.reload(config).ROOT
    finally:
        monkeypatch.undo()
        importlib.reload(config)
    assert root == (tmp_path if frozen else Path(__file__).resolve().parent.parent)

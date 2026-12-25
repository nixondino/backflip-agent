"""Drives the new window. It needs a screen."""
import threading
import time

import pytest

pytest.importorskip("pyautogui", exc_type=Exception)
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from src.agents import computer_agent as agents
from src import voice
from src.main import Backflip
from src.ui import make_app
from src.ui.popups import to_window_units


@pytest.fixture(scope="module")
def backflip():
    b = Backflip("new")
    yield b
    b.app.close()


@pytest.fixture(autouse=True)
def fresh_chat(backflip):
    backflip.app._new_chat()


def pump(b, until, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        b.app.qt.processEvents()
        if until():
            return True
        time.sleep(0.005)
    return False


def idle(b):
    return pump(b, lambda: not b.worker.is_alive()) and pump(b, lambda: not b.app._active)


def titles(app):
    top = app.tree.invisibleRootItem()
    groups = [top.child(i) for i in range(top.childCount())]
    return {g.text(0): [g.child(i).text(0) for i in range(g.childCount())] for g in groups}


class FakeAgent:
    """Takes three steps, and waits for `go` before each one."""
    go, taken, worked, owner_said_no, given = threading.Semaphore(0), [], True, False, []

    def __init__(self, hands, provider, ask_text, show, max_steps, tools):
        self.switch, self.show = hands.switch, show

    def run(self, goal, *more):
        self.given.append((goal, *more))
        for number, kind in enumerate(("open_app", "type_text", "click"), 1):
            self.action = {"action": kind, "name": "Notepad"}
            while not self.go.acquire(timeout=0.01):
                self.switch.check()
            self.switch.between_steps()
            self.taken.append(number)
            self.show(f"The screen says secret {number}")
        return "It is ready"


@pytest.fixture
def slow(backflip, monkeypatch):
    monkeypatch.setattr(FakeAgent, "go", threading.Semaphore(0))
    monkeypatch.setattr(FakeAgent, "taken", [])
    monkeypatch.setattr(FakeAgent, "given", [])
    monkeypatch.setattr(agents, "Agent", FakeAgent)
    monkeypatch.setattr(backflip, "provider", type("P", (), {"providers": []})())
    monkeypatch.setattr(backflip, "_apps", dict)
    return FakeAgent


def test_a_task_shows_its_steps_live_and_is_kept(backflip, slow):
    app = backflip.app
    app.entry.setText("write a list")
    QTest.keyClick(app.entry, Qt.Key_Return)
    assert pump(backflip, lambda: "Planning" in app.status.text()) and app.goal.text() == "write a list"
    slow.go.release()
    assert pump(backflip, lambda: "Executing" in app.status.text() and "secret 1" in app.steps.text())
    assert pump(backflip, lambda: app.bar.isVisible() and "secret 1" in app.bar.words.text()) and app.stop.isEnabled()
    slow.go.release(2)
    assert idle(backflip) and pump(backflip, lambda: "Completed" in app.status.text())
    assert [b.who for b in app.output.bubbles] == ["you", "backflip"] and app.output.bubbles[1].text() == "It is ready"
    assert not app.bar.isVisible() and not app.stop.isEnabled() and titles(app)["Chats"][0] == "write a list"
    task, steps = backflip.history.last_task(app._chat)
    assert task["state"] == "completed" and steps == ["Opened an app", "Typed text", "Clicked"]  # nothing from the screen


class Planned:
    """A provider that only plans and checks."""
    providers = []

    def __init__(self, *tasks):
        self.tasks, self.asked = tasks, []

    def decide(self, system, text, image, schema, switch, **more):
        self.asked.append(text)
        if "tasks" in schema["properties"]:
            return {"tasks": [{"agent": agent, "task": task} for agent, task in self.tasks]}
        return {"done": True, "missing": ""}


def test_a_command_with_several_jobs(backflip, slow, monkeypatch):
    from src.agents import file_agent, research_agent
    app = backflip.app

    class Files(FakeAgent):
        pass

    monkeypatch.setattr(file_agent, "FileAgent", Files)
    monkeypatch.setattr(research_agent.ResearchAgent, "run", lambda self, question, background="": ("31 degrees", True))
    monkeypatch.setattr(backflip, "provider", Planned(("research", "Weather in Chennai?"), ("files", "Write result 1 in a file"),
                                                      ("computer", "Open Notepad")))
    goal = "find the weather, save it in a file and then open Notepad"
    backflip.on_command(goal)
    assert pump(backflip, lambda: "✓  Weather" in app.plan.text() and "▶  Write" in app.plan.text() and "○  Open" in app.plan.text())
    slow.go.release(6)
    assert idle(backflip) and pump(backflip, lambda: "Completed" in app.status.text())
    assert app.output.bubbles[-1].text() == "✓ 31 degrees\n✓ It is ready\n✓ It is ready"
    text, owner, background, results = slow.given[0]
    assert text == "Write result 1 in a file" and owner == goal and results == ["31 degrees"] and "31 degrees" in background
    steps = backflip.history.last_task(app._chat)[1]
    assert steps[:3] == ["Task 1 of 3, Research agent", "Searched the web", "Task 2 of 3, Files agent"]


def test_a_website_command_goes_to_the_browser_agent(backflip, slow, monkeypatch):
    from src.agents import browser_agent
    app, made = backflip.app, []

    class Web(FakeAgent):
        def __init__(self, hands, provider, ask_text, show, max_steps, tools, browser):
            super().__init__(hands, provider, ask_text, show, max_steps, tools)
            made.append((max_steps, browser))

    monkeypatch.setattr(browser_agent, "BrowserAgent", Web)
    monkeypatch.setattr(backflip, "provider", Planned(("browser", "Collect the ten newest stories")))
    slow.go.release(3)
    backflip.on_command("collect the ten newest stories")
    assert idle(backflip) and made == [(60, backflip.browser)] and app.output.bubbles[-1].text() == "It is ready"
    assert not backflip.browser.is_open()  # nothing opened it


def test_one_job_keeps_the_owners_words_and_it_is_understood(backflip, slow, monkeypatch):
    planner = Planned(("computer", "Close Notepad"))
    monkeypatch.setattr(backflip, "provider", planner)
    slow.go.release(9)
    backflip.on_command("open Notepad")
    assert idle(backflip) and slow.given == [("open Notepad",)] and not planner.asked  # no request for a clear job
    backflip.on_command("open Notepad and write a list")
    assert idle(backflip) and slow.given[-1] == ("open Notepad and write a list",)
    backflip.on_command("now close it")
    assert idle(backflip) and slow.given[-1][:2] == ("Close Notepad", "now close it")
    assert "write a list" in planner.asked[-1] and "It is ready" in planner.asked[-1]


def test_preferences_and_apps_go_to_the_agent(backflip, slow):
    app = backflip.app
    app._show_preferences()
    box = app.preferences
    box.fields["city"].setText("Chennai")
    box.fields["more"].setText("my password is tiger")
    box.save()
    assert box.isVisible() and "Not everything" in box.hint.text()
    box.fields["more"].setText("")
    box.save()
    assert not box.isVisible()
    slow.go.release(9)
    for _ in range(3):
        backflip.on_command("open Notepad")
        assert idle(backflip)
    told = " ".join(backflip.taught("x"))
    assert "Chennai" in told and "uses most: notepad" in told and "tiger" not in told
    app._show_preferences()
    app.preferences.forget.click()
    app.preferences.close()
    assert "uses most" not in " ".join(backflip.taught("x"))


def test_pause_waits_and_goes_on(backflip, slow):
    app = backflip.app
    backflip.on_command("a longer job")
    slow.go.release()
    assert pump(backflip, lambda: slow.taken == [1] and app.pause.isEnabled())
    app.pause.click()
    slow.go.release(2)
    assert pump(backflip, lambda: "Paused" in app.status.text() and app.bar.pause.text() == "Resume")
    assert not pump(backflip, lambda: len(slow.taken) > 1, 0.4)
    app.bar.pause.click()
    assert idle(backflip) and slow.taken == [1, 2, 3]
    assert pump(backflip, lambda: "Completed" in app.status.text() and app.pause.text() == "Pause")


def test_stop_also_ends_a_pause(backflip, slow):
    app = backflip.app
    backflip.on_command("another job")
    assert pump(backflip, lambda: app.pause.isEnabled())
    app.pause.click()
    slow.go.release()
    assert pump(backflip, lambda: "Paused" in app.status.text())
    app.stop.click()
    assert idle(backflip) and slow.taken == []
    assert pump(backflip, lambda: "Idle" in app.status.text() and app.pause.text() == "Pause")
    assert "Stopped" in app.output.text() and backflip.history.last_task(app._chat)[0]["state"] == "stopped"


def test_a_running_task_stays_in_its_own_chat(backflip, slow):
    app = backflip.app
    backflip.on_command("job in the first chat")
    first = app._chat
    app._new_chat()
    slow.go.release(3)
    assert idle(backflip)
    assert not app.output.bubbles and app._chat is None
    app._show_chat(first)
    assert "It is ready" in app.output.text() and "secret 3" in app.steps.text()


def test_projects_and_deleting(backflip, monkeypatch):
    app = backflip.app
    monkeypatch.setattr(backflip, "_work_on", lambda goal: "Backflip: ok")
    app._new_project()
    app._confirm.box.setText("Shop")
    QTest.keyClick(app._confirm.box, Qt.Key_Return)
    project = backflip.history.projects()[0]["id"]
    assert app._confirm is None
    app.menu_for("project", project).actions()[0].trigger()
    backflip.on_command("price list")
    assert idle(backflip) and pump(backflip, lambda: titles(app)["Shop"] == ["price list"])
    chat = app._chat
    app.menu_for("chat", chat).actions()[1].menu().actions()[-1].trigger()
    assert titles(app)["Shop"] == [] and "price list" in titles(app)["Chats"]
    app.menu_for("chat", chat).actions()[-1].trigger()
    app._confirm.no.click()
    assert "price list" in titles(app)["Chats"]
    app.menu_for("chat", chat).actions()[-1].trigger()
    app._confirm.yes.click()
    assert "price list" not in titles(app)["Chats"] and not app.output.bubbles


@pytest.mark.parametrize("how,expected", [("yes", True), ("no", False), ("escape", False), ("close", False), ("enter", False),
                                          ("stop", False), ("timeout", False)])
def test_a_question_only_means_yes_for_yes(backflip, how, expected):
    app, result = backflip.app, []
    app.confirm_timeout = 0.3 if how == "timeout" else 1.5 if how == "enter" else 30
    threading.Thread(target=lambda: result.append(app.ask("Delete it?")), daemon=True).start()
    assert pump(backflip, lambda: app._confirm)
    asked = app._confirm
    assert pump(backflip, lambda: "Paused" in app.status.text())
    {"yes": lambda: asked.yes.click(), "no": lambda: asked.no.click(), "close": lambda: asked.close(),
     "escape": lambda: QTest.keyClick(asked, Qt.Key_Escape), "enter": lambda: QTest.keyClick(asked.no, Qt.Key_Return),
     "stop": backflip.stop, "timeout": lambda: None}[how]()
    assert pump(backflip, lambda: result) and result == [expected]
    assert pump(backflip, lambda: app._confirm is None and "Paused" not in app.status.text())


@pytest.mark.parametrize("how", ["voice", "typing"])
def test_a_question_in_words_listens(backflip, monkeypatch, how):
    result, go, app = [], threading.Event(), backflip.app

    def hear_words(ended, offer, question, *rest):
        offer("at six", 4)
        while not ended.wait(0.02):
            if go.is_set():
                return "at six"

    monkeypatch.setattr(voice, "hear_words", hear_words)
    monkeypatch.setattr(backflip, "provider", type("P", (), {"providers": []})())
    threading.Thread(target=lambda: result.append(backflip.ask_text_aloud("When?")), daemon=True).start()
    assert pump(backflip, lambda: app._confirm and app._confirm.box.text() == "at six")
    assert "4 seconds" in app._confirm.hint.text()
    if how == "typing":
        QTest.keyClicks(app._confirm.box, "x")
        assert "Press Enter" in app._confirm.hint.text()
        go.set()
        assert not pump(backflip, lambda: result, 0.3)  # what was heard no longer counts
        app._confirm.box.setText("at nine")
        QTest.keyClick(app._confirm.box, Qt.Key_Return)
    go.set()
    assert pump(backflip, lambda: result) and result == ["at six" if how == "voice" else "at nine"]


@pytest.mark.parametrize("press,expected", [("Run", "run"), ("Cancel", "cancel"), ("Edit", "edit"), (None, "run")])
def test_what_it_heard(backflip, press, expected):
    app, result = backflip.app, []
    backflip.switch.reset()
    threading.Thread(target=lambda: result.append(app.show_heard(
        voice.Heard("open notepad", "Open Notepad", True), 0.5, backflip.switch)), daemon=True).start()
    assert pump(backflip, lambda: app.card.window)
    if press:
        app.card.window.buttons[press].click()
    assert pump(backflip, lambda: result) and result == [expected]
    assert pump(backflip, lambda: app.card.window is None)
    assert press != "Edit" or app.entry.text() == "Open Notepad"
    app.entry.clear()


def test_the_bar_moves_and_never_takes_the_keyboard(backflip):
    app = backflip.app
    app.set_active("Working")
    assert pump(backflip, lambda: app.bar.isVisible() and app.bar.y() < 100)
    app.move_banner()
    assert pump(backflip, lambda: app.bar.y() > 400)
    assert app.bar.windowFlags() & Qt.WindowDoesNotAcceptFocus and not app.pause.isEnabled()
    app.set_active(None)
    assert pump(backflip, lambda: not app.bar.isVisible())


@pytest.mark.parametrize("shape", ["circle", "box", "arrow"])
def test_drawings(backflip, shape):
    app = backflip.app
    app.draw((300, 300, 400, 330), shape, "Click here")
    assert pump(backflip, lambda: app.drawings and app.drawings[-1].isVisible())
    drawing = app.drawings[-1]
    assert (drawing.x(), drawing.y()) == (286, 286) and drawing.windowFlags() & Qt.WindowTransparentForInput
    assert not drawing.grab().toImage().isNull()
    drawing.close()


def test_places_at_higher_display_scaling(backflip, monkeypatch):
    from PySide6.QtCore import QRect
    from src.ui import popups

    def screen(area, scale):
        return type("S", (), {"geometry": lambda self: QRect(*area), "devicePixelRatio": lambda self: scale})()

    monkeypatch.setattr(popups.QGuiApplication, "screens", lambda: [screen((0, 0, 1280, 720), 1.5), screen((1920, 0, 1920, 1080), 1)])
    assert to_window_units((300, 600, 450, 645)) == QRect(200, 400, 100, 30)
    assert to_window_units((2000, 100, 2100, 140)) == QRect(2000, 100, 100, 40)


def test_text_is_never_shown_as_formatting(backflip):
    app = backflip.app
    app.say("<b>hi</b> <a href='http://x'>y</a>", "backflip")
    assert pump(backflip, lambda: app.output.bubbles)
    assert app.output.bubbles[-1].textFormat() == Qt.PlainText


def test_buttons_show_listening_and_the_phone(backflip):
    app = backflip.app
    app.set_live(True)
    app.set_phone(True)
    assert pump(backflip, lambda: "Stop listening" in app.listen.text() and app.phone.text() == "Phone: on")
    app.set_live(False)
    app.set_phone(False)
    assert pump(backflip, lambda: "Stop" not in app.listen.text() and app.phone.text() == "Phone")


def test_without_the_library_the_first_window_opens(monkeypatch):
    import sys
    said = []

    class Classic:
        def __init__(self, **parts):
            pass

        say = staticmethod(said.append)

    monkeypatch.setitem(sys.modules, "src.ui.dashboard", None)
    monkeypatch.setattr("src.ui.classic.App", Classic)
    log = type("L", (), {"warning": lambda *a: None})()
    assert isinstance(make_app("new", log), Classic) and "start.bat" in said[0]


def test_a_conversation_goes_on_from_the_last_answer(backflip, monkeypatch):
    """It listens, answers aloud without a task, listens again, and knows what was said before."""
    said, asked, planned, spoken = ["what is a baker", "and in Tamil?", "stop listening"], [], [], []

    class Voice:
        def __init__(self, settings):
            pass

        def start(self, text):
            spoken.append(text)

        def finished(self, seconds):
            return True

    def hear(ended, switch, wait_seconds):
        assert not backflip.speaker.sounding()  # never at the same time
        return said.pop(0).encode()

    def understand(sound, settings, switch, gemini, count, live, names, before):
        asked.append(before)
        return voice.Heard(sound.decode(), sound.decode(), True, True)

    class Provider:
        providers = []

        def decide(self, system, text, *rest, **more):
            planned.append(text)
            return {"tasks": [], "reply": f"Answer {len(planned)}"}

    monkeypatch.setattr(voice, "hear", hear)
    monkeypatch.setattr(voice, "understand", understand)
    monkeypatch.setitem(backflip.config["voice"], "conversation_seconds", 0.1)
    monkeypatch.setattr(backflip, "provider", Provider())
    monkeypatch.setattr(backflip.speaker, "make_voice", Voice)
    monkeypatch.setattr(backflip.speaker, "on", True)
    backflip.app.listen.click()
    assert pump(backflip, lambda: not backflip.live and not backflip.worker.is_alive(), 15)
    assert spoken == ["Answer 1.", "Answer 2."] and "Assistant: Answer 1" in asked[1] and "Answer 1" in planned[1]
    assert [b.text() for b in backflip.app.output.bubbles if "Answer" in b.text()] == ["Answer 1", "Answer 2"]
    pump(backflip, lambda: False, 0.2)
    backflip.app.card.close()


def test_the_voice_button_is_remembered(backflip, monkeypatch):
    monkeypatch.setattr(backflip.speaker, "on", True)
    backflip.app.speaks.click()
    assert pump(backflip, lambda: "off" in backflip.app.speaks.text()) and backflip.history.preferences()["speak"] == "off"
    monkeypatch.setattr(backflip.speaker, "say", lambda text: None)
    backflip.app.speaks.click()
    assert pump(backflip, lambda: "on" in backflip.app.speaks.text()) and "speak" not in backflip.history.preferences()


@pytest.mark.parametrize("yes", [True, False])
def test_a_follow_up_that_it_is_not_sure_about(backflip, monkeypatch, yes):
    """Just after an answer it asks, and does not silently ignore it. Later talk in the room is ignored."""
    said, ran, threads_heard = ["first", "and tomorrow", "something else", "stop listening"], [], []

    def understand(sound, settings, switch, gemini, count, live, names, before):
        text = sound.decode()
        return voice.Heard(text, text, True, text in ("first", "stop listening"))

    monkeypatch.setattr(voice, "hear", lambda ended, switch, seconds: said.pop(0).encode())
    monkeypatch.setattr(voice, "understand", understand)
    monkeypatch.setattr(backflip, "_hear_answer", lambda ended, words, busy: yes if threads_heard.append(1) or len(threads_heard) > 1 else True)
    monkeypatch.setattr(backflip, "provider", type("P", (), {"providers": []})())
    monkeypatch.setattr(backflip, "_work_on", lambda goal: ran.append(goal) or ("Backflip: 31 degrees" if goal == "first" else None))
    titles_shown, show = [], backflip.app.card.show
    monkeypatch.setattr(backflip.app.card, "show", lambda title, *more: titles_shown.append(title) or show(title, *more))
    backflip.app.listen.click()
    assert pump(backflip, lambda: not backflip.live and not backflip.worker.is_alive(), 15)
    pump(backflip, lambda: False, 0.1)
    assert titles_shown.count("Was that for me?") == 1 and ran == (["first", "and tomorrow"] if yes else ["first"])
    backflip.app.card.close()


def test_finding_clients_goes_to_its_own_agent(backflip, slow, monkeypatch):
    from src.agents import clients_agent
    app = backflip.app

    def run(self, task, owner):
        self.show("Searching for gyms")
        self.show("Found 0 of 20. Checking lotus.example")
        return "I found only 7 of the 20 clients you wanted", False, True

    monkeypatch.setattr(clients_agent.ClientsAgent, "run", run)
    provider = Planned(("clients", "Research 20 potential clients"))
    monkeypatch.setattr(backflip, "provider", provider)
    backflip.on_command("Research 20 potential clients, organize them in Excel, and prepare a report")
    assert pump(backflip, lambda: app.output.bubbles and "only 7 of the 20" in app.output.bubbles[-1].text()) and idle(backflip)
    assert pump(backflip, lambda: "Idle" in app.status.text())  # fewer than wanted is not Completed
    assert len(provider.asked) == 1  # and it is not started again
    assert backflip.history.last_task(app._chat)[1] == ["Searching", "Checked a website"]

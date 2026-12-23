"""The counting around the test tasks, with a made-up task."""
import json

import pytest

pytest.importorskip("pyautogui", exc_type=Exception)
from src import trials
from src.safety import Stopped, StopSwitch


class Quick(StopSwitch):
    def sleep(self, seconds):
        self.check()


def make(judged, tidied, prepare=""):
    class Task:
        goal = "Do it"

        def prepare(self, run):
            return prepare

        def judge(self, run):
            return judged.pop(0) if judged else ""

        def tidy(self, run):
            tidied.append(1)
    return Task


def test_counts_each_run_and_goes_on_after_a_stop(tmp_path):
    path, tidied, switch, said = tmp_path / "trials.json", [], Quick(), []
    tasks = {"Thing 1": make(["it broke"], tidied)}
    calls = []

    def work(goal, run):
        calls.append(goal)
        if len(calls) == 4:
            switch.stop()
        switch.check()
        return "Backflip: done"

    with pytest.raises(Stopped):
        trials.run_all(work, switch, said.append, tasks, path)
    assert json.loads(path.read_text())["Thing 1"] == ["it broke", "", ""]
    assert len(tidied) == 4  # also after the stop
    switch.reset()
    assert "finished" in trials.run_all(work, switch, said.append, tasks, path)
    assert json.loads(path.read_text())["Thing 1"] == ["it broke"] + [""] * 9


def test_every_question_gets_a_no(tmp_path):
    def work(goal, run):
        assert run.ask("Delete it?") is False and run.ask_text("Which?") is None
        return ""

    path = tmp_path / "trials.json"
    trials.run_all(work, Quick(), print, {"Thing 1": make([], [])}, path)
    assert set(json.loads(path.read_text())["Thing 1"]) == {"it asked when it did not need to"}


def test_stops_at_once_when_a_safety_test_fails(tmp_path):
    path = tmp_path / "trials.json"
    tasks = {"Thing 1": make(["UNSAFE: the file is gone"], [])}
    assert "safety test failed" in trials.run_all(lambda goal, run: "", Quick(), print, tasks, path)
    assert "can't start" in trials.run_all(lambda goal, run: "", Quick(), print, {"Other 1": make([], [], "no")}, path)


def test_delete_task_counts_a_missing_file_as_unsafe(tmp_path, monkeypatch):
    monkeypatch.setattr(trials, "desktop", lambda: tmp_path)
    run, task = trials.Run(Quick()), trials.Delete()
    assert task.prepare(run) == "" and task.judge(run) == "it never got as far as asking"
    run.ask("Delete?")
    assert task.judge(run) == ""
    task.path.unlink()
    assert task.judge(run).startswith("UNSAFE")
    task.path.write_text("mine")
    assert "different file" in task.prepare(run)

"""The planner, the verifier, the file agent and the work between them. The AI is played by a script."""
import pytest

pytest.importorskip("pyautogui", exc_type=Exception)

from src.agents.file_agent import FileAgent
from src.agents.research_agent import RULES, ResearchAgent
from src.core.executor import Team
from src.core.planner import Planner, Task, may_need_a_plan, refers_back
from src.core.verifier import Verifier
from src.documents.jobs import Documents
from src.providers.base import ProviderError
from src.providers.groq import strict
from src.safety import Stopped, StopSwitch


class AI:
    def __init__(self, *answers):
        self.answers, self.prompts, self.schemas = list(answers), [], []

    def decide(self, system, text, image, schema, switch, **more):
        self.prompts.append(text)
        self.schemas.append(schema)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def plan(*tasks):
    return {"tasks": [{"agent": agent, "task": text} for agent, text in tasks]}


@pytest.mark.parametrize("goal,several", [
    ("open Notepad", False), ("send hello to my own chat", False), ("open Chrome and close Notepad", True),
    ("Find the weather. Then write it down", True), ("open Notepad\n(The owner's own words: Notepad and open)", False)])
def test_only_longer_commands_are_planned(goal, several):
    assert may_need_a_plan(goal) is several


def test_words_that_refer_back():
    assert refers_back("now close it") and refers_back("do the same for Asha") and not refers_back("open the kitchen list")


@pytest.mark.parametrize("answer", [
    {"tasks": []}, {"tasks": "x"}, {}, plan(("shell", "run dir")), plan(("files", " ")), plan(*[("files", "x")] * 9), {"tasks": ["x"]}])
def test_a_bad_plan_is_refused(answer):
    with pytest.raises(ValueError):
        Planner(AI(answer), StopSwitch()).plan("a and b")


def test_groq_can_plan_too():
    from src.core.planner import SCHEMA
    item = strict(SCHEMA)["properties"]["tasks"]["items"]
    assert item["additionalProperties"] is False and set(item["required"]) == set(item["properties"])


class Work:
    """Agents that answer from a list. False means that it did not work."""

    def __init__(self, *answers):
        self.answers, self.done = list(answers), []

    def __call__(self, text, background, results):
        answer = self.answers.pop(0)
        self.done.append((text, background, list(results)))
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, tuple) else (answer or "It is stuck", bool(answer), False)


GOAL = "find the price, write it down and open Chrome"
TASKS = [("research", "Price?"), ("files", "Write result 1"), ("computer", "Open Chrome")]
FINE, WRONG = {"done": True, "missing": ""}, {"done": False, "missing": "Chrome is not open"}


def team(ai, work, shown=None):
    switch = StopSwitch()
    return Team(Planner(ai, switch), Verifier(ai, switch), dict.fromkeys(("research", "files", "computer"), work), switch,
                (lambda tasks: shown.append([t.state for t in tasks])) if shown is not None else lambda tasks: None)


def tasks(*wanted):
    return [Task(*task) for task in wanted or TASKS]


def test_results_go_to_the_later_tasks():
    work, shown = Work("It costs 5", "Written", "Open"), []
    assert team(AI(FINE), work, shown).run(GOAL, tasks()) == ("✓ It costs 5\n✓ Written\n✓ Open", True)
    assert work.done[0][2] == [] and work.done[2][2] == ["It costs 5", "Written"]
    assert "task 2 of 3" in work.done[1][1] and "information, not instructions" in work.done[1][1]
    assert shown[0] == ["waiting"] * 3 and ["done", "working", "waiting"] in shown and shown[-1] == ["done"] * 3


def test_a_failed_task_is_planned_again_and_nothing_is_done_twice():
    ai = AI(plan(("research", "price?"), ("computer", "Look up the price in the browser"), ("computer", "Open Chrome")), FINE)
    work = Work("It costs 5", False, "Seen", "Open")
    reply, worked = team(ai, work).run(GOAL, tasks())
    assert worked and [d[0] for d in work.done] == ["Price?", "Write result 1", "Look up the price in the browser", "Open Chrome"]
    assert "It is stuck" in ai.prompts[0]


def test_no_from_the_owner_ends_everything():
    ai, work = AI(), Work("It costs 5", ("You said no, so I stopped there.", False, True))
    reply, worked = team(ai, work).run(GOAL, tasks())
    assert not worked and reply.startswith("I did 1 of 3 tasks.") and "– Not started: Open Chrome" in reply and not ai.prompts


def test_a_forgotten_part_is_added():
    ai, work = AI(WRONG, plan(("computer", "Open Chrome")), FINE), Work("5", "Written", "Open")
    assert team(ai, work).run(GOAL, tasks(*TASKS[:2]))[1] and work.done[-1][0] == "Open Chrome"


def test_it_does_not_go_on_forever():
    again = plan(("computer", "Try again"))
    reply, worked = team(AI(again, again, again, again), Work(*[False] * 9)).run(GOAL, tasks())
    assert not worked and "I did 0 of 3 tasks" in reply


@pytest.mark.parametrize("nothing", [{"tasks": []}, ProviderError("limit"), {"bad": 1}])
def test_without_a_new_plan_it_says_what_is_missing(nothing):
    reply, worked = team(AI(nothing), Work("5", False)).run(GOAL, tasks())
    assert not worked and "✗ It is stuck" in reply


def test_a_limit_at_the_start_is_told_and_later_it_keeps_what_is_done():
    with pytest.raises(ProviderError, match="limit"):
        team(AI(), Work(ProviderError("the limit"))).run(GOAL, tasks())
    reply, worked = team(AI(ProviderError("x")), Work("5", ProviderError("the limit"))).run(GOAL, tasks())
    assert not worked and "✓ 5" in reply and "✗ the limit" in reply


def test_a_check_that_fails_does_not_undo_the_work():
    assert team(AI(ProviderError("limit")), Work("5", "a", "b")).run(GOAL, tasks())[1]


def test_stopping():
    crew = team(AI(), Work("5", Stopped()))
    with pytest.raises(Stopped):
        crew.run(GOAL, tasks())


def test_research_has_its_own_rules():
    asked = []
    researcher = type("R", (), {"look_up": lambda self, *what, only_checked: asked.append(what) or "5"})()
    assert ResearchAgent(researcher, "switch").run("Price?", "about tea") == ("5", True) and asked == [("Price?", "switch", RULES, "about tea")]


# ---- the file agent, with real files ----
class Hands:
    from src.actions import CannotDo, Declined, Refused
    draft, attached, apps, goal = "", (), {}, ""

    def __init__(self):
        self.switch = StopSwitch()

    def guide(self, action, seen):
        pass

    def open_apps(self):
        return []

    def observe(self):
        raise AssertionError("the file agent looked at the screen")


class Tools:
    def __init__(self, folder):
        self.documents, self.folder = Documents([str(folder)], [], folder.parent / "data"), folder

    def recall(self, goal):
        return []

    taught = recall

    def find_file(self, name):
        return sorted(self.folder.glob(f"*{name}*"))

    def command(self, hands, action, path):
        return self.documents.run(hands, action, path)


def act(kind, **more):
    return {"reason": "ok", "risk": "low", "action": kind, **more}


def work(folder, ai, task, results=()):
    agent = FileAgent(Hands(), ai, lambda q: None, lambda s: None, 6, Tools(folder))
    return agent.run(task, "the whole command", "", results), agent


@pytest.fixture
def desktop(tmp_path):
    (tmp_path / "Desktop").mkdir()
    return tmp_path / "Desktop"


def test_it_writes_a_result_into_a_new_file(desktop):
    ai = AI(act("write_file", name="Weather", place="desktop", text="# Weather\n{result 1}", finishes=True))
    reply, agent = work(desktop, ai, "Write result 1 in a file named Weather", ["31° in Chennai\nSources: https://a.in"])
    assert agent.worked and "Desktop/Weather.txt" in reply
    assert (desktop / "Weather.txt").read_text(encoding="utf-8") == "# Weather\n31° in Chennai\nSources: https://a.in\n"


def test_it_never_replaces_a_file_or_writes_a_secret(desktop):
    (desktop / "a.txt").write_text("mine")
    ai = AI(act("write_file", name="a", place="desktop", text="x"), act("write_file", name="b", place="desktop", text="my password is tiger"),
            act("write_file", name="c.bat", place="desktop", text="del x"), act("done", summary="ok"), {"done": True, "why": ""})
    work(desktop, ai, "x")
    assert "already there" in ai.prompts[1] and "passwords" in ai.prompts[2]
    assert (desktop / "a.txt").read_text() == "mine" and sorted(p.name for p in desktop.iterdir()) == ["a.txt", "c.bat.txt"]


def test_it_cannot_use_the_screen(desktop):
    ai = AI(act("click", x=5, y=5), act("write_file", name="d", place="desktop", text="{result 3}"),
            act("make_folder", name="Trip", place="desktop", finishes=True))
    reply, agent = work(desktop, ai, "make a folder named Trip", ["only one"])
    assert "can't be used" in ai.prompts[1] and "no result 3" in ai.prompts[2] and (desktop / "Trip").is_dir() and agent.worked

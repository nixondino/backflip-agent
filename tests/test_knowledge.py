"""Files, Start menu apps, notes and web look-ups. Nothing here needs a screen."""
import os
import struct

import pytest

from src import apps, files
from src.memory import Memory
from src.providers import ProviderError
from src.research import Researcher
from src.safety import StopSwitch


def make(folder, *names):
    for age, name in enumerate(names):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
        os.utime(path, (1_000_000 - age, 1_000_000 - age))


def test_find_files(tmp_path):
    make(tmp_path, "Physics_Report.pdf", "old/physics report v1.docx", "holiday.jpg", ".hidden/physics report.pdf",
         "node_modules/physics report.js", "physics report password.txt", ".env", "server.pem")
    assert [p.name for p in files.find("physics report", [str(tmp_path)])] == [
        "Physics_Report.pdf", "physics report v1.docx"]
    make(tmp_path, "my plan.md", "sub/plan.md")
    assert [p.name for p in files.find("plan.md", [str(tmp_path)])] == ["plan.md", "my plan.md"]
    assert files.find("env", [str(tmp_path)]) == files.find("server", [str(tmp_path)]) == []
    assert files.find("", [str(tmp_path)]) == files.find("physics", [str(tmp_path / "missing")]) == []


def test_clipboard_format():
    data = files.drop_list("C:\\a b.pdf")
    assert struct.unpack("<IiiII", data[:20]) == (20, 0, 0, 0, 1)
    assert data[20:].decode("utf-16-le") == "C:\\a b.pdf\0\0"


def test_start_menu(tmp_path):
    make(tmp_path, "Spotify.lnk", "Games/Roblox Studio.lnk", "Windows PowerShell/Windows PowerShell.lnk",
         "Command Prompt.lnk", "Uninstall Foo.lnk", "Foo Help.lnk", "notes.txt")
    assert list(apps.start_menu([tmp_path])) == ["roblox studio", "spotify"]


def test_notes(tmp_path):
    memory = Memory(tmp_path)
    memory.save("How to fix Bluetooth headphones not connecting?", "1. Turn it off.", ["https://example.com/a"])
    memory.save("Change the wallpaper", "Right-click the desktop.", checked=False)
    note = (tmp_path / "Learned" / "How to fix Bluetooth headphones not connecting.md").read_text()
    assert note.startswith("---\ncreated: ") and "<https://example.com/a>" in note and "[[Backflip]]" in note
    index = (tmp_path / "Backflip.md").read_text()
    assert "[[Change the wallpaper]]" in index and "[[How to fix Bluetooth headphones not connecting]]" in index
    found = memory.recall("my bluetooth headphone is not connecting, fix it")
    assert len(found) == 1 and "Turn it off" in found[0] and "created:" not in found[0]
    assert memory.recall("open notepad and write a shopping list") == []
    assert Memory(tmp_path / "none").recall("bluetooth headphones") == []


class FakeAI:
    def decide(self, *args, **kwargs):
        return {"answer": "Probably the cable."}


def researcher(tmp_path, monkeypatch, status, message, key="k"):
    monkeypatch.setenv("GROQ_API_KEY", key)
    monkeypatch.setattr(StopSwitch, "sleep", lambda self, seconds: None)
    sent = []

    def post(url, body, headers):
        sent.append(body)
        return status, {"choices": [{"message": message}]} if status == 200 else {"error": {"message": "no"}}, {}

    r = Researcher({"model": "m"}, FakeAI(), Memory(tmp_path), post=post)
    r.sent = sent
    return r


def test_search_answer_and_sources(tmp_path, monkeypatch):
    text = "1. Restart it.【2†L6-L10】\n\nSources:\n- https://support.example.com/fix\n- https://made-up.example.com/x"
    message = {"content": text, "executed_tools": [{"output": "saw https://support.example.com/fix today"}]}
    r = researcher(tmp_path, monkeypatch, 200, message)
    answer = r.look_up("How to fix the printer?", StopSwitch())
    assert answer == "1. Restart it.\n\nSources: https://support.example.com/fix"
    assert r.sent[0]["tools"] == [{"type": "browser_search"}]
    assert "made-up" not in (tmp_path / "Learned" / "How to fix the printer.md").read_text()


@pytest.mark.parametrize("status,key", [(429, "k"), (400, "k"), (200, "")])
def test_without_search_it_says_so(tmp_path, monkeypatch, status, key):
    answer = researcher(tmp_path, monkeypatch, status, {"content": ""}, key).look_up("Why?", StopSwitch())
    assert answer.startswith("Probably the cable.") and "couldn't search the web" in answer
    assert "checked_online: false" in (tmp_path / "Learned" / "Why.md").read_text()


def test_it_asks_again_when_the_model_does_not_search(tmp_path, monkeypatch):
    """Groq now and then answers: Tool choice is required, but model did not call a tool."""
    from src.agents.research_agent import ResearchAgent
    monkeypatch.setenv("GROQ_API_KEY", "k")
    models, fails = [], [2]

    def post(url, body, headers):
        models.append(body["model"])
        assert "Today is " in body["messages"][1]["content"]
        if len(models) <= fails[0]:
            return 400, {"error": {"message": "Tool choice is required, but model did not call a tool"}}, {}
        return 200, {"choices": [{"message": {"content": "31 degrees\nSources: https://a.in/x"}}]}, {}

    agent = ResearchAgent(Researcher({"model": "small", "backup": "big"}, FakeAI(), Memory(tmp_path), post=post), StopSwitch())
    assert agent.run("Weather?") == ("31 degrees\n\nSources: https://a.in/x", True) and models == ["small", "small", "big"]
    models.clear()
    fails[0] = 9
    assert agent.run("News?") == ("I couldn't search the web for this just now.", False) and len(models) == 3
    assert not (tmp_path / "Learned" / "News.md").exists()  # nothing is learned from that


def test_no_answer_at_all(tmp_path, monkeypatch):
    r = researcher(tmp_path, monkeypatch, 500, {})
    r.provider.decide = lambda *a, **k: {}
    with pytest.raises(ProviderError):
        r.look_up("Why?", StopSwitch())


def test_many_searches_wait_for_the_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    slept, answers = [], [429, 429, 200]
    monkeypatch.setattr(StopSwitch, "sleep", lambda self, seconds: slept.append(seconds))

    def post(url, body, headers):
        status = answers.pop(0)
        return status, {"choices": [{"message": {"content": "Sources: " + " ".join(f"https://a{i}.in/" for i in range(9))}}]} if status == 200 else {"error": {"message": "limit"}}, {}

    found = Researcher({"model": "small", "backup": "big"}, FakeAI(), Memory(tmp_path), post=post).addresses("gyms", StopSwitch())
    assert len(found) == 9 and slept == [30]

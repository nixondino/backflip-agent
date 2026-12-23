"""The direct commands. The file jobs run for real, in a temporary folder."""
import os
import sys

import pytest

pytest.importorskip("pyautogui", exc_type=Exception)
from src import commands
from src.actions import BadAction, Declined, Observation, Refused, validate
from src.commands import Commands, web_address
from src.safety import Stopped, StopSwitch


class Hands:
    Refused, Declined = Refused, Declined

    def __init__(self, goal="", answer=True):
        self.ask_aloud = None
        self.goal, self.answer, self.switch, self.asked, self.opened = goal, answer, StopSwitch(), [], []

    def ask(self, question):
        self.asked.append(question)
        return self.answer

    def open_in_front(self, start, belongs, name):
        start()


@pytest.fixture
def home(tmp_path):
    for name in ("Desktop", "Documents/School/Maths", "Downloads"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "Downloads/report.pdf").write_text("x")
    (tmp_path / "private.txt").write_text("x")
    return tmp_path


@pytest.fixture
def do(home, monkeypatch):
    jobs = Commands([str(home / n) for n in ("Desktop", "Documents", "Downloads", "Missing")], ["bank", "password manager"])
    monkeypatch.setattr(os, "startfile", lambda what: do_it.opened.append(str(what)), raising=False)

    def do_it(kind, path=None, hands=None, **fields):
        return jobs.run(hands or Hands(), {"action": kind, **fields}, path)

    do_it.opened = []
    return do_it


def test_folders(home, do):
    assert do("make_folder", name="Trip") == "Checked: I made the folder Desktop/Trip."
    do("make_folder", name="Homework", place="School")
    do("make_folder", name="Week 1", place="documents\\School\\Maths")
    assert (home / "Desktop/Trip").is_dir() and (home / "Documents/School/Homework").is_dir()
    assert (home / "Documents/School/Maths/Week 1").is_dir()
    with pytest.raises(Refused, match="already there"):
        do("make_folder", name="Trip")
    (home / "Downloads/School").mkdir()
    with pytest.raises(Refused, match="More than one folder"):
        do("make_folder", name="x", place="School")


@pytest.mark.parametrize("name", ["../x", "a/b", "a\\b", "C:x", "con", "NUL.txt", ".hidden", "x.", "a?", " ", "x" * 200])
def test_bad_names(do, home, name):
    with pytest.raises(Refused):
        do("make_folder", name=name)
    with pytest.raises(Refused):
        do("rename", home / "Downloads/report.pdf", name=name)
    assert (home / "Downloads/report.pdf").exists() and not list((home / "Desktop").iterdir())


@pytest.mark.parametrize("place", ["..", "desktop/..", "C:\\Windows", "/", "nowhere", "desktop/nowhere"])
def test_bad_places(do, home, place):
    with pytest.raises(Refused):
        do("move", home / "Downloads/report.pdf", place=place)
    assert (home / "Downloads/report.pdf").exists()


def test_rename_and_move(do, home):
    old = home / "Downloads/report.pdf"
    assert "report.pdf to physics.pdf in Downloads" in do("rename", old, name="physics")
    new = home / "Downloads/physics.pdf"
    do("rename", new, name="Physics.pdf")  # only the capitals
    new = home / "Downloads/Physics.pdf"
    do("rename", new, name="tool.exe")
    new = home / "Downloads/tool.exe.pdf"
    assert new.exists()
    assert "from Downloads to Documents/School" in do("move", new, place="School")
    assert (home / "Documents/School/tool.exe.pdf").exists() and not new.exists()
    with pytest.raises(Refused, match="not there any more"):
        do("move", new, place="desktop")


def test_nothing_is_replaced(do, home):
    (home / "Desktop/report.pdf").write_text("mine")
    with pytest.raises(Refused, match="don't replace"):
        do("move", home / "Downloads/report.pdf", place="desktop")
    (home / "Downloads/b.pdf").write_text("b")
    with pytest.raises(Refused, match="don't replace"):
        do("rename", home / "Downloads/b.pdf", name="report")
    assert (home / "Desktop/report.pdf").read_text() == "mine" and (home / "Downloads/report.pdf").read_text() == "x"


def test_only_the_owners_folders(do, home):
    for path in (home / "private.txt", home / "Desktop", home, None):
        for kind, more in (("delete", {}), ("rename", {"name": "x"}), ("move", {"place": "documents"}), ("open_file", {})):
            with pytest.raises(Refused):
                do(kind, path, **more)
    with pytest.raises(Refused, match="into itself"):
        do("move", home / "Documents/School", place="documents/School/Maths")
    assert (home / "private.txt").exists() and (home / "Documents/School/Maths").is_dir()


def test_delete_asks_first(do, home, monkeypatch):
    gone = []
    monkeypatch.setattr(commands, "recycle", gone.append)
    path, no, yes = home / "Downloads/report.pdf", Hands(answer=False), Hands()
    with pytest.raises(Declined):
        do("delete", path, no)
    assert not gone and "Downloads/report.pdf" in no.asked[0]
    assert "Recycle Bin" in do("delete", path, yes) and gone == [path]
    do("delete", home / "Documents/School", yes)
    assert "a folder with 0 files" in yes.asked[1]
    yes.switch.stop()
    with pytest.raises(Stopped):
        do("delete", path, yes)


@pytest.mark.skipif(sys.platform != "win32", reason="the Recycle Bin is a Windows thing")
def test_the_real_recycle_bin(home):
    commands.recycle(home / "Downloads/report.pdf")
    commands.recycle(home / "Documents/School")
    assert not (home / "Downloads/report.pdf").exists() and not (home / "Documents/School").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_the_real_folders():
    found = commands.places(["~/Desktop", "~/Documents", "~/Downloads"])
    assert found["desktop"].is_dir() and found["documents"].is_dir()


def test_open_file(do, home):
    do("open_file", home / "Downloads/report.pdf")
    do("open_file", home / "Documents/School")
    assert len(do.opened) == 2
    for name in ("setup.exe", "run.bat", "link.lnk", "page.html", "noending"):
        (home / "Downloads" / name).write_text("x")
        with pytest.raises(Refused, match="don't open"):
            do("open_file", home / "Downloads" / name)
    assert len(do.opened) == 2


@pytest.mark.parametrize("url,goal,ask", [
    ("youtube.com", "open YouTube", False), ("https://mail.google.com", "open my gmail", False),
    ("https://www.example.co.in/", "open example", False), ("https://chatgpt.com", "open chat gpt", False),
    ("https://example.com/a?b=1", "open https://example.com/a?b=1", False),
    ("https://youtube.com/x?data=secret", "open youtube", True), ("https://youtube.com/secret", "open youtube", True),
    ("https://evil.example", "open youtube", True), ("https://youtube.com.evil.net", "open youtube", True),
    ("https://youtube.evil.net", "open youtube", True), ("http://a.co", "make a folder", True)])
def test_a_site_the_owner_did_not_name_is_asked_about(url, goal, ask):
    assert web_address(url, goal, [])[1] is ask


@pytest.mark.parametrize("url", ["file:///C:/x", "javascript:alert(1)", "http://localhost:80", "http://192.168.1.1", "ms-settings:",
                                 "https://me:pw@example.com", "mybank.com", "example.com/setup.exe", "two words.com", "\\\\server\\x", ""])
def test_addresses_it_never_opens(do, url):
    with pytest.raises(Refused):
        do("open_website", url=url)
    assert not do.opened


def test_web(do):
    do("open_website", None, Hands("open youtube"), url="youtube.com")
    do("search", query="cats & dogs", site="youtube")
    do("search", query="weather")
    assert do.opened == ["https://youtube.com", "https://www.youtube.com/results?search_query=cats+%26+dogs",
                         "https://www.google.com/search?q=weather"]
    with pytest.raises(Declined):
        do("open_website", None, Hands("read this page", answer=False), url="evil.example")
    assert len(do.opened) == 3


def test_volume(do, monkeypatch):
    pressed = []
    monkeypatch.setattr(commands.pyautogui, "press", lambda key, presses: pressed.append((key, presses)))
    do("volume", level=30)
    do("volume", direction="up")
    assert pressed == [("volumedown", 50), ("volumeup", 15), ("volumeup", 5)]


@pytest.mark.parametrize("action", [
    {"action": "rename", "file_id": 1}, {"action": "move", "file_id": 1}, {"action": "delete"}, {"action": "make_folder"},
    {"action": "open_website"}, {"action": "search", "query": "x", "site": "evil"}, {"action": "volume"},
    {"action": "volume", "level": 500}, {"action": "run", "command": "del *"}])
def test_incomplete_commands_are_rejected(action):
    with pytest.raises(BadAction):
        validate(action, Observation(None), {})

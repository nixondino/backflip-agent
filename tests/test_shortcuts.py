"""Saved shortcuts. Nothing here needs a screen."""
import pytest

from src.shortcuts import Shortcuts, split_steps


def never(question):
    raise AssertionError("it should not ask")


def make(folder, text, answer=True, words=()):
    asked, words = [], list(words)
    shortcuts = Shortcuts(folder)
    reply = shortcuts.answer(text, lambda q: asked.append(q) or answer, lambda q: asked.append(q) or (words.pop(0) if words else None))
    return shortcuts, reply, asked


@pytest.mark.parametrize("said,steps", [
    ("open Chrome; open Obsidian", ["open Chrome", "open Obsidian"]),
    ("open Chrome, then open Obsidian and then set the volume to 30", ["open Chrome", "open Obsidian", "set the volume to 30"]),
    ("open Chrome and open Obsidian, close Notepad", ["open Chrome", "open Obsidian", "close Notepad"]),
    ("1. open Chrome\n2. open Notepad\n", ["open Chrome", "open Notepad"]),
    ("1. open Chrome 2. open Notepad", ["open Chrome", "open Notepad"]),
    ("First open Chrome. Then open Notepad.", ["open Chrome", "open Notepad"]),
    ("open Notepad and write a shopping list", ["open Notepad", "write a shopping list"]),
    ("send Asha I ate and close the door; open Notepad", ["send Asha I ate and close the door", "open Notepad"]),
    ('send "hi; then open the door, then go" to Asha; open Chrome', ['send "hi; then open the door, then go" to Asha', "open Chrome"]),
    ("search for salt and pepper", ["search for salt and pepper"]),
    ("", []),
])
def test_split(said, steps):
    assert split_steps(said) == steps


@pytest.mark.parametrize("said", [
    'New shortcut "start work": open Chrome; open Obsidian',
    "new shortcut start work: open Chrome, then open Obsidian",
    "Hey Backflip, create a shortcut called start work that opens Chrome and then open Obsidian",
    "make me a new shortcut named “Start work” to open Chrome and open Obsidian.",
    'When I say "start work", open Chrome and open Obsidian',
    "Whenever I say start work, open Chrome then open Obsidian",
    'New shortcut "start work": open Chrome; open Obsidian\n(The owner\'s own words: புது shortcut)',
])
def test_make_and_run(tmp_path, said):
    shortcuts, reply, asked = make(tmp_path, said)
    assert reply.startswith("Saved.") and len(asked) == 1 and "1. open Chrome\n2. open Obsidian" in asked[0]
    for call in ("start work", "Start work.", "run start work", "Backflip, start work please", "run the shortcut start work",
                 "/start work", "my start work shortcut", "begin\n(The owner's own words: Start work)"):
        assert shortcuts.find(call)[1] == ["open Chrome", "open Obsidian"], call
    for other in ("start work at nine", "how do I start work", "work", "start", "send start work to Asha"):
        assert shortcuts.find(other) is None, other
    assert "[[start work]]" in (tmp_path / "Backflip.md").read_text().lower()


def test_it_asks_for_what_is_missing(tmp_path):
    shortcuts, reply, asked = make(tmp_path, "new shortcut", words=["good night", "close Chrome; mute the sound"])
    assert reply.startswith("Saved.") and len(asked) == 3
    assert shortcuts.find("good night")[1] == ["close Chrome", "mute the sound"]
    assert "did not make" in make(tmp_path, "new shortcut called lunch")[1]
    assert "did not save" in make(tmp_path, "new shortcut lunch: open Chrome", answer=False)[1]
    assert shortcuts.names() == ["good night"]


def test_change_list_and_remove(tmp_path):
    shortcuts = make(tmp_path, "new shortcut start work: open Chrome")[0]
    reply, asked = make(tmp_path, "change the shortcut start work: open Notepad; open Chrome")[1:]
    assert reply.startswith("Saved.") and "replaces the old one" in asked[0] and shortcuts.names() == ["start work"]
    for said in ("show my shortcuts", "What are my shortcuts?", "/shortcuts", "list all my saved shortcuts", "what shortcuts do I have"):
        assert "1. open Notepad\n2. open Chrome" in shortcuts.answer(said, never, never), said
    assert "no shortcut called" in shortcuts.answer("delete the shortcut lunch", never, never)
    assert shortcuts.answer("delete the shortcut start work", lambda q: False, never) == "OK, I kept it."
    assert "I removed" in shortcuts.answer("remove my start work shortcut", lambda q: True, never)
    assert "no shortcuts yet" in shortcuts.answer("my shortcuts", never, never)


@pytest.mark.parametrize("said", [
    "open Notepad", "create a shortcut on my desktop for Chrome", "make a shortcut to Chrome", "delete the Chrome shortcut from the desktop",
    "what is the keyboard shortcut for copy", "when I say", "delete the old report", "Remember: I use shortcuts", "show my files",
])
def test_normal_commands_are_left_alone(tmp_path, said):
    shortcuts = make(tmp_path, "new shortcut start work: open Chrome")[0]
    assert shortcuts.answer(said, never, never) is None and shortcuts.find(said) is None


@pytest.mark.parametrize("said", [
    "new shortcut stop: open Chrome", "new shortcut yes: open Chrome", "new shortcut login: type my password is tiger",
    "new shortcut pay: type 4111 1111 1111 1111", "new shortcut all: start work; open Chrome", "new shortcut loop: open Chrome; loop",
    "new shortcut long: " + "; ".join(["open Chrome"] * 11), "new shortcut " + "very " * 20 + ": open Chrome",
])
def test_what_is_not_saved(tmp_path, said):
    make(tmp_path, "new shortcut start work: open Chrome")
    shortcuts = Shortcuts(tmp_path)
    assert not shortcuts.answer(said, never, never).startswith("Saved") and shortcuts.names() == ["start work"]

"""Teaching by telling. Nothing here needs a screen."""
import pytest

from src.lessons import Lessons
from src.memory import Memory


def no(question):
    raise AssertionError("it should not ask")


@pytest.mark.parametrize("said,saved", [
    ("Remember: to open my homework, open Documents first", "to open my homework, open Documents first"),
    ("Hey Backflip, please remember that I use Chrome", "I use Chrome"),
    ("remember this: save drawings as PNG", "save drawings as PNG"),
    ("From now on, always open Notepad with a new page", "From now on, always open Notepad with a new page"),
    ("Remember: I use Chrome\n(The owner's own words: நான் Chrome use பண்றேன்)", "I use Chrome"),
])
def test_teach(tmp_path, said, saved):
    lessons = Lessons(tmp_path)
    assert lessons.answer(said, no) == f"I'll remember: {saved}"
    assert lessons.recall("anything") == [saved]
    assert "[[" + next((tmp_path / "Taught").glob("*.md")).stem + "]]" in (tmp_path / "Backflip.md").read_text()
    assert lessons.answer(said, no) == "I already remember that."


@pytest.mark.parametrize("said", ["open Notepad", "Do you remember the song?", "send 'remember the milk' to Asha",
                                  "I forgot how to change the wallpaper", "show my files"])
def test_normal_commands_are_left_alone(tmp_path, said):
    assert Lessons(tmp_path).answer(said, no) is None


@pytest.mark.parametrize("said", ["Remember: my bank password is tiger", "remember my PIN: 1234", "Remember",
                                  "Remember card 4111 1111 1111 1111", "Remember: " + "long words " * 60])
def test_what_is_not_saved(tmp_path, said):
    assert "I'll remember" not in Lessons(tmp_path).answer(said, no)
    assert not (tmp_path / "Taught").exists()


def test_list_and_forget(tmp_path):
    lessons, asked = Lessons(tmp_path), []
    assert "haven't taught me" in lessons.answer("What have I taught you?", no)
    lessons.answer("Remember: to open my homework, open Documents first", no)
    lessons.answer("Remember: use Chrome for the weather", no)
    assert lessons.answer("what have I taught you", no).count("\n- ") == 2
    assert lessons.recall("show the weather")[0] == "use Chrome for the weather"  # the best fit is first
    assert "anything like that" in lessons.answer("Forget about the piano", no)
    assert lessons.answer("Forget about my homework", lambda q: asked.append(q)) == "OK, I still remember it."
    assert "open Documents first" in asked[0]
    assert "I forgot: to open my homework" in lessons.answer("forget how to open my homework", lambda q: True)
    assert lessons.recall("homework") == ["use Chrome for the weather"]


def test_same_start_and_notes_from_the_web(tmp_path):
    lessons, start = Lessons(tmp_path), "Remember: when I ask for the monthly report of the school, open the folder "
    lessons.answer(start + "Reports", no)
    lessons.answer(start + "Old reports", no)
    Memory(tmp_path).save("How to open a report", "Click it.")
    assert len(lessons.recall("report")) == 2  # the looked-up note is not a lesson
    index = (tmp_path / "Backflip.md").read_text()
    assert index.index("you taught") < index.index("looked up") and "[[How to open a report]]" in index

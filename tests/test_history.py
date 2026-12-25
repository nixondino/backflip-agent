"""The saved chats, projects and tasks. Nothing here needs a screen."""
from src.database.database import LEFT_OUT, History


def test_chats_tasks_and_projects_stay(tmp_path):
    file = tmp_path / "new folder" / "a.db"
    history = History(file)
    work = history.new_project("Work")
    chat = history.new_chat("open   Chrome\nand search " + "very " * 20, work)
    history.add_message(chat, "you", "open Chrome")
    task = history.start_task(chat, "open Chrome", "PC")
    history.add_step(task, "Opened an app")
    history.end_task(task, "completed", "Chrome is open")
    other = history.new_chat("second")
    cut_off = history.start_task(other, "something long", "phone")
    history.close()

    history = History(file)
    assert [c["title"][:16] for c in history.chats()] == ["second", "open Chrome and "]
    task, steps = history.last_task(chat)
    assert (task["state"], task["reply"], steps) == ("completed", "Chrome is open", ["Opened an app"])
    assert history.last_task(other)[0]["id"] == cut_off and history.last_task(other)[0]["state"] == "stopped"
    history.delete_project(work)  # its chats stay
    assert len(history.chats()) == 2 and not history.projects()
    history.delete_chat(chat)
    assert not history.messages(chat) and history.last_task(chat) == (None, [])
    history.close()
    assert b"Chrome" not in file.read_bytes()


def test_secrets_are_not_saved(tmp_path):
    history = History(tmp_path / "a.db")
    chat = history.new_chat("my password is tiger")
    for text in ("my password is tiger", "type 4111 1111 1111 1111"):
        history.add_message(chat, "you", text)
        history.end_task(history.start_task(chat, text, "PC"), "completed", text)
        assert history.last_task(chat)[0]["goal"] == history.last_task(chat)[0]["reply"] == LEFT_OUT
    assert [m["text"] for m in history.messages(chat)] == [LEFT_OUT, LEFT_OUT]
    history.close()
    data = (tmp_path / "a.db").read_bytes()
    assert b"tiger" not in data and b"4111" not in data


def test_a_damaged_file_is_kept_and_a_new_one_is_used(tmp_path):
    (tmp_path / "a.db").write_bytes(b"this is not a database at all" * 100)
    history = History(tmp_path / "a.db")
    assert history.new_chat("hello") and list(tmp_path.glob("damaged-*.db"))


def test_a_problem_with_the_file_never_stops_a_task(tmp_path):
    history = History(tmp_path / "a.db")
    history.close()
    assert history.new_chat("x") is None and history.chats() == []
    history.add_message(1, "you", "x")

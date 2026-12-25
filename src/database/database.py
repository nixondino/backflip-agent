"""Chats, projects, tasks and steps, kept in one SQLite file on this PC.

It never holds passwords, keys, card numbers or anything read from the screen. Of a
step it keeps only what kind of step it was, because the AI's own words can quote the screen.
"""
import logging
import sqlite3
import threading
import time

from ..config import ROOT
from ..lessons import SECRET
from ..safety import _is_card_number

PATH = ROOT / "data" / "backflip.db"
# name: (what the window calls it, how the AI is told)
PREFERENCES = {
    "name": ("Your name", "The owner's name is {}."),
    "city": ("Your city, for weather and places", "The owner's city is {}. Use it for weather and places when no other place is named."),
    "writing": ("App you like to write in", "When the owner wants to write or note something and names no app or file, use {}."),
    "folder": ("Folder for new files", "New files go in the folder {}, when the owner names no other place."),
    "more": ("Anything else it should know", "The owner also says: {}"),
}
LEFT_OUT = "(Not saved, because it looked like a password, code or card number.)"
log = logging.getLogger("backflip")

TABLES = """
create table if not exists projects (id integer primary key, name text not null);
create table if not exists chats (id integer primary key, title text not null, used real not null,
    project_id integer references projects(id) on delete set null);
create table if not exists messages (id integer primary key, who text not null, text text not null, at real not null,
    chat_id integer not null references chats(id) on delete cascade);
create table if not exists tasks (id integer primary key, goal text not null, source text not null, state text not null,
    reply text not null default '', started real not null, ended real,
    chat_id integer not null references chats(id) on delete cascade);
create table if not exists steps (id integer primary key, text text not null, at real not null,
    task_id integer not null references tasks(id) on delete cascade);
create table if not exists preferences (name text primary key, value text not null);
create table if not exists apps (name text primary key, times integer not null, last real not null);
create index if not exists messages_of_chat on messages(chat_id);
create index if not exists tasks_of_chat on tasks(chat_id);
create index if not exists steps_of_task on steps(task_id);
"""


def safe(text):
    return LEFT_OUT if SECRET.search(text) or _is_card_number(text) else text


def short(text, length=42):
    text = " ".join(text.split())
    return text if len(text) <= length else text[:length - 1].rstrip() + "…"


class History:
    """Safe to use from any thread. A problem with the file is logged, and never stops a task."""

    def __init__(self, path=None):
        self._lock = threading.RLock()
        path = path or PATH
        try:
            self._open(path)
        except sqlite3.OperationalError as error:  # such as a read-only folder
            log.warning("history: using memory only: %s", error)
            self._open(":memory:")
        except sqlite3.DatabaseError as error:  # a damaged file is kept, and a new one is started
            log.warning("history: starting a new file: %s", error)
            self._db.close()
            path.rename(path.with_name(f"damaged-{int(time.time())}.db"))
            self._open(path)
        self._do("update tasks set state = 'stopped' where state = 'working'")  # Backflip was closed in the middle

    def _open(self, path):
        if path != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        for setting in ("foreign_keys = on", "secure_delete = on", "synchronous = normal"):
            self._db.execute(f"pragma {setting}")
        self._db.executescript(TABLES)

    def _do(self, sql, *values):
        """Changes something. Returns the id of a new row, or None if it did not work."""
        with self._lock:
            try:
                return self._db.execute(sql, values).lastrowid
            except sqlite3.Error as error:
                log.warning("history: not saved: %s", error)

    def _get(self, sql, *values):
        with self._lock:
            try:
                return self._db.execute(sql, values).fetchall()
            except sqlite3.Error as error:
                log.warning("history: cannot read: %s", error)
                return []

    def close(self):
        with self._lock:
            self._db.close()

    # ---- chats and projects ----
    def new_chat(self, first_words, project=None):
        return self._do("insert into chats (title, used, project_id) values (?, ?, ?)", short(safe(first_words)) or "New chat",
                        time.time(), project)

    def chats(self):
        return self._get("select * from chats order by used desc")

    def rename_chat(self, chat, title):
        self._do("update chats set title = ? where id = ?", short(title, 80), chat)

    def move_chat(self, chat, project):
        self._do("update chats set project_id = ? where id = ?", project, chat)

    def delete_chat(self, chat):
        self._do("delete from chats where id = ?", chat)

    def new_project(self, name):
        return self._do("insert into projects (name) values (?)", short(name, 60))

    def projects(self):
        return self._get("select * from projects order by name collate nocase")

    def rename_project(self, project, name):
        self._do("update projects set name = ? where id = ?", short(name, 60), project)

    def delete_project(self, project):
        """Its chats are kept."""
        self._do("delete from projects where id = ?", project)

    # ---- what was said and done ----
    def add_message(self, chat, who, text):
        self._do("insert into messages (chat_id, who, text, at) values (?, ?, ?, ?)", chat, who, safe(text), time.time())
        self._do("update chats set used = ? where id = ?", time.time(), chat)

    def messages(self, chat, limit=200):
        """The newest ones, oldest first."""
        return self._get("select * from messages where chat_id = ? order by id desc limit ?", chat, limit)[::-1]

    def start_task(self, chat, goal, source):
        return self._do("insert into tasks (chat_id, goal, source, state, started) values (?, ?, ?, 'working', ?)",
                        chat, safe(goal), source, time.time())

    def add_step(self, task, text):
        self._do("insert into steps (task_id, text, at) values (?, ?, ?)", task, text, time.time())

    def end_task(self, task, state, reply=""):
        """state is "completed", "stopped" or "failed"."""
        self._do("update tasks set state = ?, reply = ?, ended = ? where id = ?", state, safe(reply), time.time(), task)

    def last_task(self, chat):
        """(the task, its steps), or (None, [])"""
        found = self._get("select * from tasks where chat_id = ? order by id desc limit 1", chat)
        if not found:
            return None, []
        return found[0], [row["text"] for row in self._get("select text from steps where task_id = ? order by id", found[0]["id"])]

    # ---- about the owner ----
    def preferences(self):
        return {row["name"]: row["value"] for row in self._get("select * from preferences")}

    def save_preferences(self, values):
        """Returns the names of the ones that were refused, because they look like a password or card number."""
        refused = []
        for name, value in values.items():
            value = " ".join(value.split())[:300]
            if safe(value) == LEFT_OUT:
                refused.append(name)
            elif value:
                self._do("insert into preferences values (?, ?) on conflict (name) do update set value = excluded.value", name, value)
            else:
                self._do("delete from preferences where name = ?", name)
        return refused

    def count_app(self, name):
        self._do("insert into apps values (?, 1, ?) on conflict (name) do update set times = times + 1, last = excluded.last",
                 name, time.time())

    def top_apps(self, limit=5):
        """The apps that were opened at least three times, the most used first."""
        return self._get("select * from apps where times >= 3 order by times desc, last desc limit ?", limit)

    def forget_apps(self):
        self._do("delete from apps")

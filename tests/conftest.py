"""Tkinter windows must be cleaned up in the main thread, so do that between tests."""
import gc

import pytest

from src.database import database


@pytest.fixture(autouse=True, scope="session")
def own_history(tmp_path_factory):
    """The tests never touch the real chats."""
    database.PATH = tmp_path_factory.mktemp("data") / "backflip.db"


@pytest.fixture(autouse=True)
def tidy_windows():
    yield
    gc.collect()

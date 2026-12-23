"""Tkinter windows must be cleaned up in the main thread, so do that between tests."""
import gc

import pytest


@pytest.fixture(autouse=True)
def tidy_windows():
    yield
    gc.collect()

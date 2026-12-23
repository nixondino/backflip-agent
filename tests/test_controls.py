"""Reading a text box, with the Windows library faked."""
import contextlib
import sys
from types import SimpleNamespace as Fake

import pytest

from src import controls


def box(kind="EditControl", name="Type a message", patterns=None, children=(), password=False):
    return Fake(ControlTypeName=kind, Name=name, IsPassword=password, GetChildren=lambda: list(children),
                GetPattern=lambda number: (patterns or {}).get(number),
                BoundingRectangle=Fake(left=1, top=2, right=3, bottom=4))


@pytest.mark.parametrize("item,text", [
    (box(patterns={1: Fake(DocumentRange=Fake(GetText=lambda n: "hello\n"))}), "hello"),
    (box(patterns={2: Fake(Value="hello")}), "hello"),
    (box(children=[box("GroupControl", "", children=[box("TextControl", "hello")])]), "hello"),
    (box(kind="GroupControl"), ""),
    (box(kind="ButtonControl", name="Send message"), None),
    (box(password=True), None),
    (None, None),
])
def test_focused_box(monkeypatch, item, text):
    monkeypatch.setitem(sys.modules, "uiautomation", Fake(
        UIAutomationInitializerInThread=contextlib.nullcontext, GetFocusedControl=lambda: item,
        PatternId=Fake(TextPattern=1, ValuePattern=2)))
    assert controls.focused_box() == (None if text is None else ("Type a message", text, (1, 2, 3, 4)))

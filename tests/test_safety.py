import copy

import pytest

from src.config import load_config
from src.safety import Blocklist, StopSwitch, Stopped, open_chat, review
from src.windows import WindowInfo

CONFIG = load_config()


@pytest.mark.parametrize("window,blocked", [
    (WindowInfo("Untitled - Notepad", "notepad.exe"), False),
    (WindowInfo("Vault", "bitwarden.EXE"), True),
    (WindowInfo("My Bank - Google Chrome", "chrome.exe"), True),
    (WindowInfo("Embankment photos - Google Chrome", "chrome.exe"), False),
    (WindowInfo("Mum", "WhatsApp.exe"), False),
    (WindowInfo("(3) WhatsApp - Google Chrome", "chrome.exe"), False),
    (WindowInfo("My Bank", "WhatsApp.exe"), True),
    (None, True),
])
def test_blocklist(window, blocked):
    assert bool(Blocklist(CONFIG).reason(window)) is blocked


def test_chats_are_recognised_even_when_allowed():
    blocklist = Blocklist(CONFIG)
    assert blocklist.is_chat(WindowInfo("Mum", "WhatsApp.exe"))
    assert blocklist.is_chat(WindowInfo("(3) WhatsApp - Google Chrome", "chrome.exe"))
    assert not blocklist.is_chat(WindowInfo("Untitled - Notepad", "notepad.exe"))


def test_only_the_allowed_chat_is_unblocked():
    config = copy.deepcopy(CONFIG)
    config["chats"]["allowed"] = ["whatsapp.exe", "WhatsApp"]
    blocklist = Blocklist(config)
    assert blocklist.reason(WindowInfo("WhatsApp", "WhatsApp.exe")) is None
    assert blocklist.reason(WindowInfo("Chat", "Telegram.exe"))


@pytest.mark.parametrize("action,target,in_chat,expected", [
    ({"action": "click", "risk": "low"}, "File", False, "allow"),
    ({"action": "click", "risk": "low"}, "Send message", False, "ask"),
    ({"action": "click", "risk": "high"}, "File", False, "ask"),
    ({"action": "click", "risk": "low"}, "Sender name", False, "allow"),
    ({"action": "press_keys", "keys": "Alt+F4"}, "", False, "ask"),
    ({"action": "press_keys", "keys": ["enter"]}, "", True, "ask"),
    ({"action": "press_keys", "keys": "enter"}, "", False, "allow"),
    ({"action": "type_text", "text": "hello"}, "", True, "allow"),
    ({"action": "type_text", "text": "hello\n"}, "", True, "allow"),  # typed as Shift+Enter
    ({"action": "click", "risk": "low"}, "Firewall & network protection", False, "refuse"),
    ({"action": "type_text", "text": "4111 1111 1111 1111"}, "", False, "refuse"),
])
def test_review(action, target, in_chat, expected):
    assert review(action, target, in_chat) == expected


def test_stop_switch():
    switch = StopSwitch()
    switch.check()
    switch.stop()
    with pytest.raises(Stopped):
        switch.sleep(10)
    switch.reset()
    switch.check()


@pytest.mark.parametrize("names,goal,expected", [
    (["Asha K", "Video call"], "send hello to Asha", ("Asha K", True)),
    (["Menu", "Lakshmi"], "Send hi to Laxshmi", ("Lakshmi", True)),
    (["Ravi", "WhatsApp"], "Open WhatsApp and send hello to Asha", ("Ravi", False)),
    (["+00 1234 (You)"], "send hello to my own chat", ("+00 1234 (You)", True)),
    (["+00 1234 (You)"], "send hello to Asha", ("+00 1234 (You)", False)),
    (["Video call", "WhatsApp"], "send hello to Asha", ("", False)),
])
def test_open_chat(names, goal, expected):
    assert open_chat(names, goal) == expected


@pytest.mark.parametrize("name,expected", [("Voice call", "ask"), ("Video call", "ask"), ("Join", "ask"),
                                           ("End call", "allow"), ("Calls", "allow"), ("Asha", "allow")])
def test_calls(name, expected):
    assert review({"action": "click"}, name, True) == expected


def test_pausing_never_gets_in_the_way_of_stopping():
    from src.safety import Stopped, StopSwitch
    switch = StopSwitch()
    switch.between_steps()  # not paused, so it goes straight on
    switch.pause()
    assert switch.is_paused
    switch.stop()
    with pytest.raises(Stopped):
        switch.between_steps()
    switch.pause()  # too late, it has stopped
    assert not switch.is_paused

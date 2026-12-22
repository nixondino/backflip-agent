import copy

import pytest

from src.config import load_config
from src.safety import Blocklist, Stopped, StopSwitch, review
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

"""The global stop key.

pynput has a ready-made GlobalHotKeys, but it ignores key presses made by
software, such as the on-screen keyboard or key-remapping tools. A stop key
has to work however it is pressed, so this one accepts every press.
"""
from pynput import keyboard


def listen(combination, callback):
    """Returns a listener thread that calls callback when the keys are pressed."""
    hotkey = keyboard.HotKey(keyboard.HotKey.parse(combination), callback)
    listener = keyboard.Listener(
        on_press=lambda key: hotkey.press(listener.canonical(key)),
        on_release=lambda key: hotkey.release(listener.canonical(key)),
    )
    listener.daemon = True
    return listener

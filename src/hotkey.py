"""The global stop key.

pynput has a ready-made GlobalHotKeys, but it ignores key presses made by
software, such as the on-screen keyboard or key-remapping tools. A stop key
has to work however it is pressed, so this one accepts every press.
"""
from pynput import keyboard


def listen_while_held(combination, pressed, released):
    """Calls pressed() when all the keys are down, and released() when one goes up."""
    keys, down, active = set(keyboard.HotKey.parse(combination)), set(), False

    def on_press(key):
        nonlocal active
        key = listener.canonical(key)
        if key in keys:
            down.add(key)
            if down == keys and not active:  # a held key repeats, so only the first counts
                active = True
                pressed()

    def on_release(key):
        nonlocal active
        down.discard(listener.canonical(key))
        if active and down != keys:
            active = False
            released()

    listener = keyboard.Listener(on_press=on_press, on_release=on_release)
    listener.daemon = True
    return listener


def listen(combination, callback):
    """Returns a listener thread that calls callback when the keys are pressed."""
    hotkey = keyboard.HotKey(keyboard.HotKey.parse(combination), callback)
    listener = keyboard.Listener(
        on_press=lambda key: hotkey.press(listener.canonical(key)),
        on_release=lambda key: hotkey.release(listener.canonical(key)),
    )
    listener.daemon = True
    return listener

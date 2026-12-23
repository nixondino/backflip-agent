"""Opening a chat and sending a message, always in the same order.

The model only says who and what. Which boxes to click is decided here, because
the model kept choosing the wrong ones.
"""
import logging
import re

import pyautogui

from .safety import COMMON, clean_name, match_chat, means_own_chat, open_chat as read_open_chat, shares_a_word

log = logging.getLogger("backflip")


def _middle(rect):
    return (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2


def _log_layout(hands, window, area=(0, 0, 0.5, 0.4)):
    """Notes what kinds of things are in one part, without any names or messages."""
    left, top, *_ = window.rect
    for item in hands.eyes.named_items(window, area)[:40]:
        words = [w if w in COMMON else "*" for w in re.findall(r"\w+", item.name.lower())[:6]]
        log.info("chat layout: %s %s at %s,%s", item.kind, words, item.rect[0] - left, item.rect[1] - top)


def find_search_box(hands, window):
    """The search box above the list of chats. The one inside a chat is on the right, so it never counts."""
    for turn in range(40):  # an app that was just opened can take half a minute to load
        items = [c for c in hands.eyes.named_items(window, (0, 0, 0.45, 0.3)) if not c.is_password]
        if any(c.kind == "Edit" or "search" in c.name.lower() for c in items):
            break
        # A loaded window without a search box has plenty else in it.
        if turn >= 5 and len(items) > 15:
            break
        hands.switch.sleep(0.75)
    boxes = [c for c in items if c.kind == "Edit"] or [
        c for c in items if "search" in c.name.lower() and c.kind in ("ComboBox", "Text", "Button", "Group", "Custom")]
    if boxes:
        named = [c for c in boxes if "search" in c.name.lower()] or boxes
        return min(named, key=lambda c: c.rect[0]).rect
    pyautogui.hotkey("ctrl", "f")
    hands.switch.sleep(0.6)
    box = hands.eyes.focused_box()
    left, _, right, _ = window.rect
    if box and _middle(box[2])[0] < left + (right - left) * 0.45:
        return box[2]
    _log_layout(hands, window)
    return None


def find_rows(hands, window, column, who):
    """The chats in the list that fit, best first. Each is (score, label, place)."""
    left, top, right, bottom = window.rect
    items = hands.eyes.named_items(window, (0, 0, 0.5, 1))
    items = [c for c in items if column[0] - 30 <= _middle(c.rect)[0] <= column[2] + 30 and c.rect[1] >= column[3]
             and c.rect[3] - c.rect[1] < (bottom - top) / 4]
    # Below this heading are old messages that contain the word, not people.
    end = min((c.rect[1] for c in items if c.kind != "Edit" and c.name.strip().lower() == "messages"), default=bottom)
    rows = []
    for item in sorted(items, key=lambda c: (c.rect[0] - c.rect[2]) * (c.rect[3] - c.rect[1])):  # biggest first
        score, middle = match_chat(who, item.name), _middle(item.rect)
        # The parts of a row come after the row itself, so they are not counted twice.
        if score and item.rect[1] < end and not any(r[2][1] <= middle[1] < r[2][3] for r in rows):
            rows.append((score, item.name, item.rect))
    return sorted(rows, key=lambda r: (-r[0], r[2][1]))


def _wait_for_rows(hands, window, column, who, seconds):
    """Waits until the list has a match that has stopped moving."""
    before = []
    for _ in range(int(seconds / 0.4)):
        hands.switch.sleep(0.4)
        rows = find_rows(hands, window, column, who)
        if rows and rows == before:
            return rows
        before = rows
    return before


def open_chat(hands, window, who):
    """Opens the chat with this person and checks the name at the top."""
    own = means_own_chat(who)

    def at_top():
        names = [clean_name(n) for n in hands.chat_names(window)]
        best = max(names, key=lambda n: match_chat(who, n), default="")
        if best and match_chat(who, best):
            return best, match_chat(who, best)
        return read_open_chat(names, who)[0], 0

    name, score = at_top()
    if score != 3:
        column = find_search_box(hands, window)
        if not column:
            raise hands.Refused("I can't find the search box above the list of chats")
        _show_all_chats(hands, window, column)
        if not own:  # our own chat cannot be found by searching for "(You)", so only look in the list
            _search(hands, window, column, who)
        rows = _wait_for_rows(hands, window, column, who, 5)
        if not rows:
            log.info("chat: no match in the list")
            _log_layout(hands, window)
            raise hands.CannotDo(
                "I couldn't find your own chat, the one marked (You), in the list of chats. Nothing was sent. "
                "If you pin it to the top of the list, I can find it." if own else
                f'I couldn\'t find a chat called "{who}". Nothing was sent. How is the name written in the app?')
        best = [r for r in rows if r[0] == rows[0][0]]
        if len(best) > 1 and ("pick", who.lower()) not in hands.doubted:
            hands.doubted.add(("pick", who.lower()))
            raise hands.Refused("More than one chat fits: " + "; ".join(r[1][:40] for r in best[:4])
                                + ". Ask the owner which one, then use the full name")
        label, place = best[0][1], best[0][2]
        log.info("chat: opening a match, score %s of %s found", best[0][0], len(rows))
        hands.click_at(_middle(place), window)
        for _ in range(12):  # up to 5 seconds
            hands.switch.sleep(0.4)
            name, score = at_top()
            if name and own and not score and shares_a_word(label, name):
                score = 3  # the top shows only the number, which is also in the row we clicked
            if score:
                break
        if name and not score:
            raise hands.Refused(f"The chat that opened looks like {name!r}, not {who!r}")
    log.info("chat: open, checked at the top: %s", bool(score))
    if score and (own and means_own_chat(hands.goal) or match_chat(who, hands.goal) or shares_a_word(who, hands.goal)):
        hands.opened = name
    _go_to_message_box(hands, window)
    return f"The chat {name!r} is open." if score else "A chat opened, but I can't read its name. Check the picture."


def _show_all_chats(hands, window, column):
    """An old search, a filter such as Favourites, or another page would hide chats."""
    _focus_search(hands, window, column)
    pyautogui.hotkey("ctrl", "a")
    pyautogui.press("backspace")
    pyautogui.press("esc")  # an empty search shows old searches instead of the chats
    hands.switch.sleep(0.4)
    for item in hands.eyes.named_items(window, (0, 0, 0.5, 0.35)):
        words = item.name.lower().split()
        in_filters = column[0] - 100 <= item.rect[0] and 0 <= item.rect[1] - column[3] < 100
        if (item.kind in ("Button", "TabItem", "RadioButton", "ListItem") and in_filters
                and words[:1] == ["all"] and len(words) <= 3):
            hands.click_at(_middle(item.rect), window)
            hands.switch.sleep(0.5)
            log.info("chat: chose the All filter")
            return


def _search(hands, window, column, text):
    _focus_search(hands, window, column)
    hands.type_into(text, window)


def _focus_search(hands, window, column):
    hands.click_at(_middle(column), window)
    for _ in range(5):
        hands.switch.sleep(0.2)
        box = hands.eyes.focused_box()
        if box and column[0] - 30 <= _middle(box[2])[0] <= column[2] + 30:
            break
    if box and not column[0] - 30 <= _middle(box[2])[0] <= column[2] + 30:
        raise hands.Refused("The search box above the list of chats did not open")


def _message_box(hands, window):
    """The focused text box, if it is the one for messages. None if Windows will not say."""
    box = hands.eyes.focused_box()
    if not box:
        return None
    left, top, right, bottom = window.rect
    x, y = _middle(box[2])
    return box if x > left + (right - left) * 0.26 and y > top + (bottom - top) * 0.5 else False


def _go_to_message_box(hands, window):
    if _message_box(hands, window):
        return
    boxes = [c for c in hands.eyes.named_items(window, (0.26, 0.7, 1, 1)) if c.kind == "Edit" and not c.is_password]
    if boxes:
        hands.click_at(_middle(max(boxes, key=lambda c: c.rect[1]).rect), window)
        hands.switch.sleep(0.4)
    if _message_box(hands, window) is False:
        raise hands.Refused("The chat is open, but I can't get to its message box")


def _left_over(box):
    """Text that was in the box already. Some apps report the grey hint as text."""
    text = box[1] if box else ""
    return "" if not text or text == box[0] or re.match(r"(type|write|send)?\s*a? ?message\b", text, re.I) else text


def send_message(hands, window, who, text):
    """Opens the chat, types, asks the owner, sends, and checks that it left the box."""
    note = open_chat(hands, window, who)
    _clear_message_box(hands, window)
    hands.perform({"action": "type_text", "text": text}, hands.look())
    hands.switch.sleep(0.3)
    box = _message_box(hands, window)
    if box and not box[1]:
        raise hands.Refused("The message did not go into the message box")
    return f"{note} {hands.perform({'action': 'press_keys', 'keys': 'enter'}, hands.look())}"


def send_approved(hands, window, text):
    """Sends a message in the open chat that the owner has just approved word for word."""
    _go_to_message_box(hands, window)
    _clear_message_box(hands, window)
    hands.perform({"action": "type_text", "text": text}, hands.look())
    hands.switch.sleep(0.3)
    box = _message_box(hands, window)
    if box is False or box and re.findall(r"\w+", box[1]) != re.findall(r"\w+", text):
        if box:
            pyautogui.hotkey("ctrl", "a")
            pyautogui.press("backspace")
        hands.draft = ""
        raise hands.Refused("what is in the message box is not what you approved")
    if not hands.check_chat(window)[1]:
        raise hands.Refused("I can't read whose chat is open any more")
    hands.same_window(window)
    pyautogui.press("enter")
    return hands._after_sending(True, box)


def _clear_message_box(hands, window):
    """Old text would be sent together with the new message, so ask and remove it."""
    old = _left_over(_message_box(hands, window))
    if old:
        if not hands.confirm(f"The message box in this chat already has text in it:\n\n\"{old[:300]}\"\n\n"
                             "Can I replace it with the new message?", window, aloud=True):
            raise hands.Declined("You said no")
        pyautogui.hotkey("ctrl", "a")
        pyautogui.press("backspace")
        hands.switch.sleep(0.2)


def _count(hands, window, path):
    """How many times the file's name can be seen in the chat."""
    return sum(path.name.lower() in c.name.lower() for c in hands.eyes.named_items(window, (0.26, 0, 1, 1)))


def send_file(hands, window, who, path):
    """Opens the chat, asks the owner, then attaches the file and sends it."""
    open_chat(hands, window, who)
    _clear_message_box(hands, window)
    chat, _ = hands.check_chat(window)
    if not hands.confirm(f"I want to send this file.\n\n{chat}\n\nFile: {path}\n\nGo ahead?", window, aloud=True):
        raise hands.Declined("You said no")
    hands.check_chat(window)  # the popup takes time, and the chat must still be the same
    _go_to_message_box(hands, window)
    before = _count(hands, window, path)
    hands.paste_file(path, window)
    for _ in range(20):  # up to 10 seconds until the app shows the file
        hands.switch.sleep(0.5)
        if _count(hands, window, path) > before:
            break
    else:
        _log_layout(hands, window, (0.26, 0, 1, 1))
        raise hands.CannotDo("I pasted the file, but the chat app did not show it, so I did not send it. "
                             "Please have a look at the chat.")
    hands.switch.sleep(0.7)
    hands.look()  # stops here if another window came to the front
    pyautogui.press("enter")
    hands.switch.sleep(2)
    log.info("chat: pressed enter to send a file")
    return "I pressed Enter to send the file. Check the picture to see that it is in the chat."

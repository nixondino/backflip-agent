"""Saved shortcuts: a name for a few commands, such as "start work".

The owner makes one with: New shortcut "start work": open Chrome; open Obsidian
Saying, typing or texting just the name then runs the commands one after another.
What a shortcut is and when it runs is decided here, not by the AI. Each step is an
ordinary command, so it follows the same safety rules and asks the same questions.
"""
import re
import threading
from datetime import date

from .config import ROOT
from .lessons import SECRET, START
from .memory import write_index
from .safety import _is_card_number

QUOTE = "\"'“”‘’`"
KIND = r"(?:new|save|create|make|add|set up|change|edit|update|replace)\b(?:\s+(?:me|a|an|the|my|new|saved))*\s+shortcut"
# New shortcut "start work": ...   Create a shortcut called start work that opens ...
NEW = re.compile(START + KIND + r"\b\W*(?:(?:called|named|name)\b\W*)?(.*)", re.IGNORECASE | re.DOTALL)
# When I say "start work", open ...
WHEN = re.compile(START + r"when(?:ever)? i (?:say|type|text|write)\s+(.*)", re.IGNORECASE | re.DOTALL)
QUOTED = re.compile(rf"\s*[{QUOTE}]([^{QUOTE}]+)[{QUOTE}]\s*(.*)", re.DOTALL)
PARTS = re.compile(r"\s*(.+?)\s*(?::|,|\n|\bthat\b|\bwhich\b|\bto\b)\s*(.*)", re.IGNORECASE | re.DOTALL)
LIST = re.compile(START + r"(?:(?:what are|what|show|list|tell me|which)\b(?:\s+(?:me|all|of|my|the|saved|have|i))*\s+)?(?:my |saved )*"
                  r"shortcuts(?:\s+(?:do i have|have i got|are there|i have))?\W*$", re.IGNORECASE)
REMOVE = re.compile(START + r"(?:delete|remove|forget)\s+(.*)", re.IGNORECASE | re.DOTALL)
RUN = re.compile(r"^(?:(?:run|start|do|use|play|open)\s+)?(?:(?:the|my)\s+)?(?:saved\s+)?shortcut\s+(.+)$|^(?:run|do)\s+(.+)$|^(?:(?:the|my)\s+)?(.+)\s+shortcut$")
ELSEWHERE = re.compile(r"\b(desktop|taskbar|start menu|folder|file|keyboard|chrome|browser)\b", re.IGNORECASE)  # a Windows shortcut

VERBS = ("open|close|go|search|google|play|send|type|turn|set|start|run|show|make|create|delete|move|rename|find|write|mute|"
         "unmute|look|tell|message|reply|press|click|switch|lower|raise|draw|ask")
SURE = re.compile(r"\s*(?:\n|;|(?:,|\.)\s*(?:and\s+)?then\b,?|[.,]\s+(?=\d+[.)]\s))\s*", re.IGNORECASE)
LIKELY = re.compile(rf"\s*(?:,\s*(?:and\s+)?|\s(?:and\s+)?then\s+|\sand\s+)(?=(?:{VERBS})\b)", re.IGNORECASE)
# The rest of such a step can be the words of a message, so a comma or "and" does not end it.
WORDS = re.compile(r"^(?:send|type|write|reply|tell|message|search|google|look|ask|draw)\b", re.IGNORECASE)
TAKEN = {"stop", "start", "help", "yes", "no", "cancel", "run", "ok", "okay", "shortcut", "shortcuts", "send it", "listen"}
MOST_STEPS, LONGEST_STEP, LONGEST_NAME = 10, 400, 40


def _plain(text):
    """The words only, so that "Start work." and "start work" are the same."""
    text = re.sub(START, "", text, flags=re.IGNORECASE)
    return " ".join(re.findall(r"\w+", re.sub(rf"[{QUOTE}]", "", text).lower())).removesuffix(" please")


def split_steps(text):
    """The commands in one sentence or list. Words in quotes are never split."""
    kept = []

    def keep(match):
        kept.append(match[0])
        return f"\0{len(kept) - 1}\0"

    text = re.sub(r"\"[^\"\n]*\"|“[^”\n]*”", keep, text)
    if re.match(r"\s*1[.)]\s", text):  # a numbered list on one line
        text = re.sub(r"\s+(?=\d+[.)]\s)", "\n", text)
    steps = []
    for part in SURE.split(text):
        while part:
            cut = None if WORDS.match(part) else LIKELY.search(part)
            steps.append(part[:cut.start()] if cut else part)
            part = part[cut.end():] if cut else ""
    steps = (re.sub(r"\0(\d+)\0", lambda m: kept[int(m[1])], step) for step in steps)
    steps = (re.sub(r"^\W*(?:\d+[.)]\s*)?(?:(?:first|and|then|finally)\b,?\s*)*", "", step, flags=re.IGNORECASE)
             if step.strip()[:1] not in QUOTE else step for step in steps)
    return [step for step in (s.strip().rstrip(".,;").strip() for s in steps) if step]


def _numbered(steps):
    return "\n".join(f"{i}. {step}" for i, step in enumerate(steps, 1))


class Shortcuts:
    def __init__(self, folder=ROOT / "vault"):
        self.vault, self.folder, self._lock = folder, folder / "Shortcuts", threading.Lock()

    def names(self):
        return [name for name, _, _ in self._all()]

    def find(self, text):
        """(name, steps) if the command is only the name of a shortcut, otherwise None."""
        said, *own = text.split("\n(The owner's own words:", 1)  # voice.py adds the spoken words
        for words in (said, *(o.strip().rstrip(")") for o in own)):
            words = _plain(words)
            run = RUN.match(words)
            wanted = {words, *(run.groups() if run else ())}
            for name, steps, _ in self._all():
                if _plain(name) in wanted:
                    return name, steps
        return None

    def answer(self, text, ask, ask_text):
        """Makes, lists or removes shortcuts and returns the reply. None means it is something else."""
        text = text.split("\n(The owner's own words:", 1)[0].strip()
        if LIST.match(text):
            found = self._all()
            if not found:
                return 'You have no shortcuts yet. To make one: New shortcut "start work": open Chrome; open Obsidian'
            return "Your shortcuts:\n" + "\n".join(f'\n"{name}"\n{_numbered(steps)}' for name, steps, _ in found)
        when, new = WHEN.match(text), NEW.match(text)
        if when:
            name, steps = self._take_apart(when[1])
            return self._make(name, steps, ask, ask_text) if name and steps else None
        if new:
            if re.match(r"\s*(?:on|to|for|in|of|from|key)\b", new[1], re.IGNORECASE):
                return None  # such as "create a shortcut on my desktop"
            return self._make(*self._take_apart(new[1]), ask, ask_text)
        remove = REMOVE.match(text)
        if remove and re.search(r"\bshortcut\b", remove[1], re.IGNORECASE):
            return self._remove(remove[1], ask)
        return None

    @staticmethod
    def _take_apart(text):
        """(name, the words for the steps), where either can be empty."""
        found = QUOTED.match(text)
        if not found:
            found = PARTS.match(text)
        if not found:
            return text.strip(f" .,:{QUOTE}\n"), ""
        steps = re.sub(r"^(?:[\s:,.-]|(?:that|which|to|with|you should|i want you to|please|do|the steps?)\b)+", "", found[2], flags=re.IGNORECASE)
        # "a shortcut that opens Chrome" means the command "open Chrome"
        steps = re.sub(r"^(open|close|start|play|search|send|type|show|run|turn|write|go)(?:e?s)\b", r"\1", steps, flags=re.IGNORECASE)
        return found[1].strip(f" .,:{QUOTE}\n"), steps

    def _make(self, name, words, ask, ask_text):
        if not _plain(name):
            name = (ask_text('What should I call the shortcut? For example "start work".') or "").strip(f" .,:{QUOTE}\n")
            if not _plain(name):
                return "OK, I did not make a shortcut."
        if len(name) > LONGEST_NAME:
            return 'That name is too long. Try it like this: New shortcut "start work": open Chrome; open Obsidian'
        if _plain(name) in TAKEN:
            return f'I already use "{name}" for something else. Please choose another name.'
        if not words.strip():
            words = ask_text(f'What should I do for "{name}"? Say or type the steps in order, with "then" or ";" between them.') or ""
        steps = split_steps(words)
        if not steps:
            return "OK, I did not make a shortcut."
        if len(steps) > MOST_STEPS or any(len(step) > LONGEST_STEP for step in steps):
            return f"That is too long. A shortcut can have {MOST_STEPS} steps of up to {LONGEST_STEP} letters each."
        if any(SECRET.search(step) or _is_card_number(step) for step in (name, *steps)):
            return "That looks like it has a password, code or card number in it, so I did not save it."
        old = self._called(name)
        for step in steps:
            inside = self.find(step)
            if inside or _plain(step) == _plain(name):
                return f'A shortcut cannot run another shortcut or itself, so "{step}" does not work as a step.'
        if not ask(f'Save the shortcut "{name}"?{" It replaces the old one." if old else ""}\n\n{_numbered(steps)}'):
            return "OK, I did not save it."
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = old[2] if old else self._free_path(name)
            path.write_text(f"---\ncreated: {date.today()}\ntags:\n  - shortcut\n---\n# {name}\n\n{_numbered(steps)}\n\n"
                            "Back to [[Backflip]]\n", encoding="utf-8")
            write_index(self.vault)
        return f'Saved. Say, type or text "{name}" to run it.'

    def _remove(self, what, ask):
        named = " ".join(re.sub(r"\b(?:the|my|saved|shortcut|called|named)\b", " ", what, flags=re.IGNORECASE).split())
        found = self._called(named)
        if not found:
            if ELSEWHERE.search(what):
                return None
            return f'I have no shortcut called "{named}". Say "Show my shortcuts" to see them.'
        name, steps, path = found
        if not ask(f'Remove the shortcut "{name}"?\n\n{_numbered(steps)}'):
            return "OK, I kept it."
        with self._lock:
            path.unlink(missing_ok=True)
            write_index(self.vault)
        return f'I removed the shortcut "{name}".'

    def _called(self, name):
        return next((s for s in self._all() if _plain(s[0]) == _plain(name)), None)

    def _free_path(self, name):
        title = re.sub(r'[\\/:*?"<>|#^\[\]\n\r]+', " ", name).strip(" .") or "Shortcut"
        path, number = self.folder / f"{title}.md", 2
        while path.exists():
            path, number = self.folder / f"{title} {number}.md", number + 1
        return path

    def _all(self):
        """(name, steps, file) for every shortcut. The notes can also be edited in Obsidian."""
        found = []
        for path in sorted(self.folder.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            title = re.search(r"^# (.+)$", text, re.MULTILINE)
            steps = [s.strip()[:LONGEST_STEP] for s in re.findall(r"^\d+\. (.+)$", text, re.MULTILINE)][:MOST_STEPS]
            if steps:
                found.append((title[1].strip() if title else path.stem, steps, path))
        return found

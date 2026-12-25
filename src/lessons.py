"""What the owner teaches by saying "Remember: to do X, first do Y".

Lessons are kept apart from looked-up notes, because they are the owner's own words and
notes from the web are not. Only a command that starts with "Remember" or "From now on"
can add one, and this is decided here, not by the AI. A lesson changes how Backflip
works, never the safety rules: those are in the code and do not read lessons.
"""
import re
import threading
from datetime import date

from .config import ROOT
from .memory import _words, write_index
from .safety import _is_card_number

START = r"^\W*(?:(?:hey|ok|okay)\W+)?(?:backflip\W+)?(?:please\W+)?"
TEACH = re.compile(START + r"(?:remember|from now on)\b", re.IGNORECASE)
FORGET = re.compile(START + r"forget\b(?:\s+(?:about|that|how to))?\W*(.*)", re.IGNORECASE | re.DOTALL)
LIST = re.compile(START + r"(?:what (?:have|did) i (?:taught|teach|told|tell) you|(?:what do you remember|what did you learn)\b"
                  r"|(?:show|list)\b.*\b(?:lessons|i taught you))", re.IGNORECASE)
SECRET = re.compile(r"\b(?:password|passcode|passwd|otp|pin|cvv|api key|secret key)\b.*(?:\bis\b|[:=]|\d)", re.IGNORECASE)
INDIAN_PIN = re.compile(r"\bpin(?:\s?code)?\W{0,3}[1-9]\d{2}\s?\d{3}\b", re.IGNORECASE)  # part of an address, not a secret
LONGEST, MOST = 500, 4000  # letters in one lesson, and in all that go to the AI with a command


def holds_secret(text):
    """True if a line of the text looks like a password, code or card number."""
    return bool(SECRET.search(INDIAN_PIN.sub("", text))) or _is_card_number(text)


class Lessons:
    def __init__(self, folder=ROOT / "vault"):
        self.vault, self.folder, self._lock = folder, folder / "Taught", threading.Lock()

    def answer(self, text, ask):
        """Handles a command about lessons and returns the reply. None means it is a normal command."""
        text = text.split("\n(The owner's own words:", 1)[0].strip()  # voice.py adds the spoken words
        if TEACH.match(text):
            return self._teach(text)
        forget = FORGET.match(text)
        if forget:
            return self._forget(forget[1], ask)
        if LIST.match(text):
            found = [lesson for _, lesson in self._all()]
            return "You taught me:\n" + "\n".join(f"- {f}" for f in found) if found else "You haven't taught me anything yet."
        return None

    def recall(self, goal):
        """The lessons to use for this goal, the best fitting ones first."""
        wanted, chosen, size = _words(goal), [], 0
        for _, lesson in sorted(self._all(), key=lambda pair: -len(_words(pair[1]) & wanted)):
            size += len(lesson)
            if size > MOST:
                break
            chosen.append(lesson)
        return chosen

    def _all(self):
        """(file, lesson) for every note in the folder, the oldest first."""
        found = []
        for path in sorted(self.folder.glob("*.md"), key=lambda p: (p.stat().st_mtime, p.name)):
            text = path.read_text(encoding="utf-8").split("---\n", 2)[-1].split("\nBack to [[", 1)[0].strip()
            if text:
                found.append((path, text[:LONGEST]))
        return found

    def _teach(self, text):
        lesson = re.sub(START + r"remember\b\W*(?:(?:that|this)\b\W*)?", "", text, flags=re.IGNORECASE).strip()
        if not _words(lesson):
            return 'Tell me what to remember, for example "Remember: to open my homework, open Documents first".'
        if SECRET.search(lesson) or _is_card_number(lesson):
            return "That looks like a password, code or card number, so I did not save it."
        if len(lesson) > LONGEST:
            return f"That is too long to remember. Please keep each one under {LONGEST} letters."
        if any(old.lower() == lesson.lower() for _, old in self._all()):
            return "I already remember that."
        title = re.sub(r'[\\/:*?"<>|#^\[\]\n\r]+', " ", lesson)[:60].strip(" .") or "Lesson"
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            path, number = self.folder / f"{title}.md", 2
            while path.exists():
                path, number = self.folder / f"{title} {number}.md", number + 1
            path.write_text(f"---\ncreated: {date.today()}\ntags:\n  - taught\n---\n{lesson}\n\nBack to [[Backflip]]\n",
                            encoding="utf-8")
            write_index(self.vault)
        return f"I'll remember: {lesson}"

    def _forget(self, what, ask):
        wanted = _words(what)
        scored = [(len(_words(lesson) & wanted), path, lesson) for path, lesson in self._all()]
        score, path, lesson = max(scored, key=lambda s: s[0], default=(0, None, ""))
        if not score:
            return "I haven't been taught anything like that. Say \"What have I taught you?\" to see the list."
        if not ask(f"I want to forget this:\n\n{lesson}\n\nGo ahead?"):
            return "OK, I still remember it."
        with self._lock:
            path.unlink(missing_ok=True)
            write_index(self.vault)
        return f"I forgot: {lesson}"

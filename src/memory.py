"""What Backflip has learned, kept as notes in an Obsidian vault.

The notes are plain Markdown, so they work without Obsidian too. To browse them,
choose "Open folder as vault" in Obsidian and pick the vault folder.
Only answers that were looked up are saved here, and lessons.py saves what the owner
teaches. Chats and screens never are.
"""
import re
import threading
from datetime import date

from .config import ROOT

COMMON = set("""a about all an and any are be by can computer could do does fix for from get have help how i in into is
it laptop look make me my not of on open or owner own pc please search show tell that the their them then there this to
up use user want was way what when where which why windows with words work you your""".split())


def _words(text):
    return {w.rstrip("s") for w in re.findall(r"[^\W_]{2,}", text.lower())} - COMMON


def write_index(vault):
    """The front page of the vault, with links to every note."""
    text = "# Backflip\n"
    for title, folder in (("Your shortcuts", "Shortcuts"), ("Things you taught Backflip", "Taught"), ("Things Backflip has looked up", "Learned")):
        names = sorted(p.stem for p in (vault / folder).glob("*.md"))
        if names:
            text += f"\n{title}:\n\n" + "\n".join(f"- [[{n}]]" for n in names) + "\n"
    (vault / "Backflip.md").write_text(text, encoding="utf-8")


class Memory:
    def __init__(self, folder=ROOT / "vault"):
        self.folder, self._lock = folder, threading.Lock()

    def save(self, question, answer, sources=(), checked=True):
        """Writes a note, or replaces the note about the same question."""
        title = re.sub(r'[\\/:*?"<>|#^\[\]\n\r]+', " ", question).strip()[:80].strip(" .") or "Note"
        links = "\n".join(f"- <{url}>" for url in sources) or "- none given"
        note = (f"---\ncreated: {date.today()}\ntags:\n  - learned\nchecked_online: {str(checked).lower()}\n---\n"
                f"# {title}\n\n{answer.strip()}\n\n## Sources\n{links}\n\nBack to [[Backflip]]\n")
        with self._lock:
            learned = self.folder / "Learned"
            learned.mkdir(parents=True, exist_ok=True)
            (learned / f"{title}.md").write_text(note, encoding="utf-8")
            write_index(self.folder)
        return title

    def recall(self, goal, limit=2):
        """Returns the text of the notes that fit this goal best."""
        wanted, scored = _words(goal), []
        for path in (self.folder / "Learned").glob("*.md"):
            title = _words(path.stem)
            shared = len(title & wanted)
            if shared >= 2 or (title and shared == len(title)):
                scored.append((shared / len(title), path))
        notes = []
        for _, path in sorted(scored, key=lambda pair: -pair[0])[:limit]:
            text = path.read_text(encoding="utf-8").split("---\n", 2)[-1]
            notes.append(text.split("\nBack to [[", 1)[0].strip()[:1500])
        return notes

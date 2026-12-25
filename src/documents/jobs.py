"""The file agent's jobs with documents. The rules of commands.py apply here too: only the owner's own folders, and nothing is replaced."""
import datetime
import logging
import os
import re
import time

from ..commands import USES_FILE, Commands
from ..files import SKIPPED_FOLDERS, is_secret
from ..lessons import holds_secret
from . import organise, reader, report, sheets

log = logging.getLogger("backflip")
IN_THE_CLOUD = 0x1000 | 0x400000  # Windows marks files that are not downloaded yet, such as in OneDrive
_texts = {}  # what was read before, by (path, time, size), so that the next search is fast


class Documents(Commands):
    uses_file = (*USES_FILE, "tidy_table", "add_rows")

    def __init__(self, folders, blocked, data):
        super().__init__(folders, blocked)
        self.data, self.undo = data, organise.Undo(data / "organised.json")

    # ---- reading ----
    def folder(self, hands, place):
        """The files directly in a folder, newest first."""
        return self.safely(hands, "list_folder", lambda: organise.loose_files(self._place(place)))

    def read(self, hands, path):
        self.hands = hands
        self._check_ours(path)
        return self.safely(hands, "read_document", lambda: hands.switch.wait_for(lambda: self._text(path)))

    def _text(self, path, seconds=90, pictures=True):
        info = path.stat()
        key = (str(path), info.st_mtime, info.st_size, pictures)
        if key not in _texts:
            text = reader.read(path, self.hands.switch.check, seconds, pictures)
            while len(_texts) >= 300 or sum(map(len, _texts.values())) > 30_000_000:
                _texts.pop(next(iter(_texts)))
            _texts[key] = text
        return _texts[key]

    def search(self, hands, query, place="", seconds=45):
        """Finds documents by what is in them. Returns ([(path, passage)], what was looked at)."""
        self.hands = hands
        words = [word for word in re.findall(r"\w+", query.lower()) if len(word) > 1]
        if not words:
            raise hands.Refused("Give at least one word to look for")
        return self.safely(hands, "search_documents", lambda: hands.switch.wait_for(lambda: self._search_in(words, place, seconds)))

    def _search_in(self, words, place, seconds):
        files, seen = [], set()
        for folder in [self._place(place)] if place else self.places.values():
            for where, inside, names in os.walk(folder):
                self.hands.switch.check()
                inside[:] = [d for d in inside if not d.startswith(".") and d.lower() not in SKIPPED_FOLDERS]
                for name in names:
                    path = folder.__class__(where) / name
                    if path.suffix.lower() in reader.READERS and path.suffix.lower() not in reader.PICTURES and not is_secret(name) and not name.startswith("~$") and path not in seen:
                        seen.add(path)
                        try:
                            info = path.stat()
                        except OSError:
                            continue
                        if not getattr(info, "st_file_attributes", 0) & IN_THE_CLOUD:
                            files.append((info.st_mtime, path))
        found, looked, end = [], 0, time.monotonic() + seconds
        for _, path in sorted(files, key=lambda f: f[0], reverse=True):
            self.hands.switch.check()
            if time.monotonic() > end:
                break
            looked += 1
            try:
                text = self._text(path, 10, pictures=False)
            except (reader.CannotRead, OSError):
                text = ""  # its name can still fit
            points = reader.score(words, path.stem, text)
            if points:
                found.append((points, path, reader.passage(words, text)))
        found.sort(key=lambda f: -f[0])
        note = f"I looked in {looked} documents" + (f", the newest of {len(files)}, because time was up" if looked < len(files) else "")
        return [(path, words_there) for _, path, words_there in found[:10]], note

    # ---- sorting a folder ----
    def _organise(self, action, _):
        place = self._place(action.get("place") or "downloads")
        organise.check_place(place)
        files = organise.loose_files(place)
        if action.get("chosen"):  # the agent's own groups, as {file: folder}
            chosen = action["chosen"]
            if any(path not in files for path in chosen):
                raise ValueError(f"some of those files are not directly in {self.where(place)}. Use list_folder again")
            moves = [(path, self._name(folder)) for path, folder in chosen.items()]
        else:
            moves = organise.plan(files, action.get("by") or "kind")
        if not moves:
            return f"There are no loose files to sort in {self.where(place)}."
        answer = self.hands.ask(organise.preview(self.where(place), moves, len(files) - len(moves)))
        log.info("asked first: %s", "yes" if answer else "no")
        self.hands.switch.check()
        if not answer:
            raise self.hands.Declined("You said no")
        done, failed = self.undo.move(place, moves, self.hands.switch.check)
        folders = {}
        for _, folder in moves:
            folders[folder] = folders.get(folder, 0) + 1
        problem = f" {len(failed)} could not be moved, perhaps because they are open: {', '.join(failed[:5])}." if failed else ""
        return (f"I sorted {done} files in {self.where(place)}: " + ", ".join(f"{folder} {count}" for folder, count in sorted(folders.items(), key=lambda f: -f[1]))
                + f".{problem} \"Undo the sorting\" puts them back.")

    def _undo_organise(self, action, _):
        place, done, failed = self.undo.undo(self.hands.switch.check)
        return f"I put {done} files back in {self.where(place)}." + (f" {failed} were changed or moved since then, so I left them." if failed else "")

    # ---- making files ----
    def _new_file(self, action, ending):
        name = re.sub(r"\.(xlsx?|csv|docx?|txt|md|pdf)$", "", action["name"].strip(), flags=re.IGNORECASE) + ending
        if is_secret(name):
            raise ValueError("I don't use names that look like a password file")
        path = self._place(action.get("place") or "documents") / self._name(name)
        if path.exists():
            raise FileExistsError
        return path

    def _no_secrets(self, *texts):
        if any(holds_secret(str(text)) for text in texts):
            raise ValueError("I don't write passwords, codes or card numbers in files")

    def _make_excel(self, action, _):
        columns = [" ".join(str(c).split())[:80] for c in action["columns"]]
        rows = [["" if cell is None else str(cell) for cell in row] for row in action["rows"]]
        wrong = next((row for row in rows if len(row) != len(columns)), None)
        if wrong is not None:
            raise ValueError(f"every row needs {len(columns)} values, one for each column, but one has {len(wrong)}: {' / '.join(wrong)[:80]}")
        self._no_secrets(*(cell for row in rows for cell in row))
        bad = next((cell for row in rows for cell in row if cell.startswith("=") and not sheets.is_formula(cell)), None)
        if bad and not action.get("from_web"):
            raise ValueError(f"I don't write the formula {bad[:60]}. Only simple ones, such as =B2*C2 or =SUM(B2:B9)")
        path = self._new_file(action, ".xlsx")
        table = sheets.Table(action.get("sheet") or path.stem, columns, rows, 1)
        sheets.make(path, table, action.get("totals") or (), formulas=not action.get("from_web"))
        return f"I made the Excel file {self.where(path)}, with {len(rows)} rows and the columns {', '.join(columns)}." + (
            f" The last row adds up {', '.join(action['totals'])}." if action.get("totals") else "")

    def _tidy_table(self, action, path):
        """Makes a tidy copy. The old file stays as it is."""
        table = sheets.load(path, action.get("sheet") or "", self.hands.switch.check)
        new, done = sheets.tidy(table, action.get("sort_by") or "", action.get("descending") is True, action.get("remove_duplicates") is True,
                                action.get("columns") or (), action.get("filter_column") or "", str(action.get("filter_value") or ""))
        target = self._new_file({**action, "name": action.get("name") or f"{path.stem} tidy", "place": action.get("place") or self.where(path.parent)}, ".xlsx")
        sheets.make(target, new, action.get("totals") or ())
        return (f"I made {self.where(target)} from {path.name}, with {len(new.rows)} rows" + (f": {', '.join(done)}" if done else "")
                + (f", with a total of {', '.join(action['totals'])}" if action.get("totals") else "") + f". {path.name} itself is not changed.")

    def _add_rows(self, action, path):
        """Changes a file that is there, so it asks first and keeps a copy of the old one."""
        columns, rows = [str(c) for c in action["columns"]], [["" if cell is None else str(cell) for cell in row] for row in action["rows"]]
        if any(len(row) != len(columns) for row in rows):
            raise ValueError(f"every row needs {len(columns)} values, one for each column")
        self._no_secrets(*(cell for row in rows for cell in row))
        if sheets.is_delicate(path):
            raise ValueError("I only add rows to normal .xlsx files without charts, pictures or macros, because saving could damage those. "
                             "tidy_table can make a copy that I can add to")
        lines = "\n".join("- " + ", ".join(f"{c}: {v}"[:80] for c, v in zip(columns, row) if v) for row in rows[:10])
        more = f"\n... and {len(rows) - 10} more" if len(rows) > 10 else ""
        answer = self.hands.ask(f"I want to add {len(rows)} row{'s' * (len(rows) != 1)} to {self.where(path)}:\n\n{lines}{more}\n\nGo ahead?")
        log.info("asked first: %s", "yes" if answer else "no")
        self.hands.switch.check()
        if not answer:
            raise self.hands.Declined("You said no")
        backup = self.data / "backup" / f"{datetime.datetime.now():%Y-%m-%d %H%M%S} {path.name}"
        sheets.add_rows(path, columns, rows, backup, action.get("sheet") or "")
        return f"I added {len(rows)} rows to {self.where(path)}. A copy of the old file is in data/backup."

    def _write_report(self, action, _):
        sections = [(str(s.get("heading", "")).strip(), str(s.get("text", "")).strip()) for s in action["sections"]]
        if not all(heading and text for heading, text in sections):
            raise ValueError("every section needs a heading and a text")
        self._no_secrets(action["title"], *(line for _, text in sections for line in text.split("\n")))
        table, source = None, action.get("table_path")
        if source:
            self._check_ours(source)
            table = sheets.load(source, action.get("sheet") or "", self.hands.switch.check)
            if action.get("table_columns"):  # only some of them, so that it fits on the page
                chosen = [table.columns.index(column) for column in action["table_columns"]]
                table = sheets.Table(table.sheet, action["table_columns"], [[row[i] for i in chosen] for row in table.rows], table.header)
        path = self._new_file(action, ".docx")
        report.write(path, action["title"].strip(), sections, table, source.stem if source else "")
        words = len(reader.read(path).split())
        return f"I wrote the report {self.where(path)}, with {len(sections)} sections and about {words} words" + (
            f", and the table of {source.name} with {sum(not sheets.is_total(row) for row in table.rows)} rows." if table else ".")

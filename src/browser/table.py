"""The table that the browser agent fills. A fact only gets in when it is really on the page that is open."""
import csv
import io
import re

MOST_ROWS, MOST_COLUMNS = 500, 12
NOTHING = {"", "-", "n/a", "none", "unknown", "not found", "not given", "not listed", "not stated"}


def _plain(text):
    return re.sub(r"[^\w]+", " ", text.lower().replace("_", " ")).strip()


def is_on_page(fact, page_text):
    """True if the fact can be read on the page. Small differences in wording are fine, other numbers are not."""
    wanted, page = _plain(fact), _plain(page_text)
    if wanted in page:
        return True
    found, solid = set(page.split()), re.sub(r"\D", "", page_text)
    words = wanted.split()
    numbers = [w for w in words if any(c.isdigit() for c in w)]
    if any(n not in found and (len(n) < 5 or re.sub(r"\D", "", n) not in solid) for n in numbers):
        return False
    rest = [w for w in words if w not in numbers and len(w) > 2]
    return bool(numbers or rest) and sum(w in found for w in rest) >= 0.7 * len(rest)


class Table:
    def __init__(self):
        self.columns, self.rows, self.sources = [], [], []

    def add(self, columns, rows, page_text, source):
        """Adds the rows that are right. Returns (how many were added, what was wrong with the others)."""
        columns = [str(c).strip()[:60] for c in columns]
        if not self.columns:
            if not 1 <= len(columns) <= MOST_COLUMNS or len({c.lower() for c in columns}) != len(columns) or not all(columns):
                raise ValueError(f"a table needs 1 to {MOST_COLUMNS} columns with different names")
            self.columns = columns
        elif [c.lower() for c in columns] != [c.lower() for c in self.columns]:
            raise ValueError(f"the table already has the columns {', '.join(self.columns)}. Use exactly those")
        added, wrong = 0, []
        for row in rows:
            cells = [" ".join(str(cell if cell is not None else "").split())[:500] for cell in row]
            cells = ["" if cell.lower() in NOTHING else cell for cell in cells]
            if len(cells) != len(self.columns) or not cells[0]:
                wrong.append(f"{' / '.join(cells)[:60]}: it needs {len(self.columns)} values, and the first one can't be empty")
                continue
            made_up = [cell for cell in cells if cell and not is_on_page(cell, page_text)]
            if made_up:
                wrong.append(f"{cells[0][:60]}: \"{made_up[0][:80]}\" is not on this page")
                continue
            old = next((i for i, r in enumerate(self.rows) if _plain(r[0]) == _plain(cells[0])), None)
            if old is None:
                if len(self.rows) >= MOST_ROWS:
                    raise ValueError("the table is full")
                self.rows.append(cells)
                self.sources.append([source])
                added += 1
            else:  # the same thing again: only fill the gaps
                gaps = [i for i, cell in enumerate(self.rows[old]) if not cell and cells[i]]
                for i in gaps:
                    self.rows[old][i] = cells[i]
                if gaps and source not in self.sources[old]:
                    self.sources[old].append(source)
                added += bool(gaps)
        return added, wrong

    def as_csv(self):
        """Opens in Excel. A cell that Excel would run as a formula is made harmless."""
        def safe(cell):
            return "'" + cell if re.match(r"[=@\t\r]|[+-](?![\d\s().-]*$)", cell) else cell

        file = io.StringIO()
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow([*self.columns, "Source"])
        for row, sources in zip(self.rows, self.sources):
            writer.writerow([safe(cell) for cell in (*row, " ".join(sources))])
        return file.getvalue()

    def as_text(self, most=40):
        lines = [" | ".join(self.columns)] + [" | ".join(row) for row in self.rows[:most]]
        return "\n".join(lines + ([f"... and {len(self.rows) - most} more"] if len(self.rows) > most else []))

"""Excel files: reading a table, making a new file, adding rows and tidying. The numbers are worked out by code, not by the AI."""
import csv
import datetime
import io
import os
import re
import shutil
import zipfile
from dataclasses import dataclass

from .sums import Sums

MOST_ROWS, MOST_COLUMNS = 20000, 60
AS_WORDS = re.compile(r"\b(?:phone|mobile|tel|telephone|whatsapp|fax|contact|zip|pin|postal|code|id|no|number|account|sku|isbn|gst|gstin)\b", re.IGNORECASE)
NUMBER = re.compile(r"-?(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?")
MONEY = re.compile(r"(-?)([₹$€£])\s?(\d[\d,]*(?:\.\d+)?)")
FUNCTIONS = {"SUM", "AVERAGE", "COUNT", "COUNTA", "COUNTIF", "SUMIF", "AVERAGEIF", "MIN", "MAX", "ROUND", "IF"}
FORMULA = re.compile(r"""=(?:"[^"\n]*"|\$?[A-Z]{1,3}\$?\d{1,6}(?![\w(])|[A-Z]+(?=\()|\d+(?:\.\d+)?|[-+*/(),:%&<>=^ ])+""")
TOTAL = re.compile(r"\s*(?:grand |sub ?)?totals?\b", re.IGNORECASE)
DELICATE = ("xl/charts/", "xl/drawings/", "xl/pivotTables/", "xl/slicers/", "xl/externalLinks/", "xl/media/", "xl/threadedComments/", "xl/vbaProject")


@dataclass
class Table:
    sheet: str
    columns: list
    rows: list
    header: int  # the row with the column names, from 1


class Amount(float):
    """A number that is shown in its own way, such as money or a percentage."""
    look = "General"


def _symbol(look):
    """The money or percent sign in a number format. Windows writes [$₹-4009] for rupees, and [$-409] is only a language."""
    found = re.search(r"[₹$€£%]", re.sub(r"\[\$-[^\]]*\]", "", look or "").replace("[$", "["))
    return found[0] if found else ""


def _amount(number, look):
    amount = Amount(number)
    amount.look = look
    return amount


# ---- values ----
def as_value(text, column=""):
    """Numbers and dates that are written as text become real ones, so that Excel can count with them. Returns (value, format)."""
    if not isinstance(text, str):
        return text, None
    text = text.strip()
    if AS_WORDS.search(column):
        return text, None
    if NUMBER.fullmatch(text) and not re.match(r"-?0\d", text):
        plain = text.replace(",", "")
        if len(re.sub(r"\D", "", plain)) < 10 or "," in text or "." in text and len(plain) < 16:  # a longer one is a phone number or an ID
            return (float(plain) if "." in plain else int(plain)), ("#,##0.00" if "." in plain else "#,##0") if "," in text else None
    if money := MONEY.fullmatch(text):
        amount = float(money[3].replace(",", "")) * (-1 if money[1] else 1)
        return _amount(amount, f'"{money[2]}"#,##0' + (".00" if "." in money[3] else "")), None
    if re.fullmatch(r"-?\d+(?:\.\d+)?\s?%", text):
        return _amount(float(text.rstrip("% ")) / 100, "0.##%" if "." in text else "0%"), None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return datetime.date.fromisoformat(text), "yyyy-mm-dd"
        except ValueError:
            pass
    return text, None


def is_formula(text):
    """True for a simple sum. Anything that could reach another file or the internet is not allowed."""
    return bool(isinstance(text, str) and FORMULA.fullmatch(text) and len(text) < 300
                and set(re.findall(r"([A-Z]+)\(", re.sub(r'"[^"]*"', "", text))) <= FUNCTIONS)


def shown(value):
    if value is None:
        return ""
    if isinstance(value, datetime.datetime) and value.time() == datetime.time():
        value = value.date()
    if isinstance(value, Amount):
        symbol = _symbol(value.look)
        if symbol == "%":
            return f"{round(value * 100, 2):g}%"
        return ("-" if value < 0 else "") + symbol + (f"{abs(value):,.0f}" if float(value).is_integer() else f"{abs(value):,.2f}")
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() and abs(value) < 1e15 else str(round(value, 10))
    return " ".join(str(value).split())


# ---- reading ----
def _grids(path, check=lambda: None):
    """Every sheet as (name, rows of values)."""
    if path.suffix.lower() in (".csv", ".tsv"):
        from .reader import plain_text
        text = plain_text(path)
        try:
            kind = csv.Sniffer().sniff(text[:5000], ",;\t|")
        except csv.Error:
            kind = "excel-tab" if path.suffix.lower() == ".tsv" else "excel"
        yield path.stem, [[cell or None for cell in row] for row in csv.reader(io.StringIO(text), kind)]
        return
    from openpyxl import load_workbook
    values, formulas = (load_workbook(path, read_only=True, data_only=done) for done in (True, False))
    try:
        for sheet in values.worksheets:
            if sheet.sheet_state != "visible":
                continue
            rows = []
            looks = {}
            for row, written in zip(sheet.iter_rows(values_only=True), formulas[sheet.title].iter_rows()):
                check()
                # A sum that Excel has not worked out yet has no value, so it is worked out below.
                rows.append([w.value if v is None and isinstance(w.value, str) and w.data_type == "f" else v for v, w in zip(row, written)])
                for i, cell in enumerate(written):
                    if cell.value is not None and _symbol(cell.number_format):
                        looks[len(rows) - 1, i] = cell.number_format
                if len(rows) > MOST_ROWS:
                    break
            while rows and not any(cell is not None for cell in rows[-1]):
                rows.pop()
            sums = Sums(rows)
            rows = [[sums.value(r, c) for c in range(len(row))] for r, row in enumerate(rows)]
            for (r, c), look in looks.items():
                if r < len(rows) and isinstance(rows[r][c], (int, float)) and not isinstance(rows[r][c], bool):
                    rows[r][c] = _amount(rows[r][c], look)
            yield sheet.title, rows
    finally:
        values.close()
        formulas.close()


def _find_table(name, grid):
    """The first row that is about as wide as the rest, with only words, holds the column names."""
    filled = [sum(cell not in (None, "") for cell in row) for row in grid]
    widest = max(filled, default=0)
    for number, row in enumerate(grid[:30]):
        cells = [cell for cell in row if cell not in (None, "")]
        if filled[number] >= max(1, 0.6 * widest) and all(isinstance(c, str) and not NUMBER.fullmatch(c.strip()) and c[:1] != "=" for c in cells):
            last = max(i for i, cell in enumerate(row) if cell not in (None, ""))
            columns = []
            for i, cell in enumerate(row[:last + 1]):
                title = " ".join(str(cell or f"Column {i + 1}").split())[:80]
                columns.append(title if title.lower() not in [c.lower() for c in columns] else f"{title} {i + 1}")
            rows = [list(r[:last + 1]) + [None] * (last + 1 - len(r)) for r in grid[number + 1:]]
            return Table(name, columns, [r for r in rows if any(c not in (None, "") for c in r)], number + 1)
    return None


def load(path, sheet="", check=lambda: None):
    """The table in a file. Values that are written as text become numbers where they are numbers."""
    from .reader import check_size
    check_size(path)
    names = []
    for name, grid in _grids(path, check):
        names.append(name)
        if sheet and name.lower() != sheet.strip().lower():
            continue
        table = _find_table(name, grid)
        if table:
            table.rows = [[as_value(cell, column)[0] if cell != "" else None for cell, column in zip(row, table.columns)] for row in table.rows]
            return table
    if sheet and sheet.strip().lower() not in [name.lower() for name in names]:
        raise ValueError(f"there is no sheet \"{sheet[:40]}\". The sheets are: {', '.join(names)}")
    raise ValueError("there is no table with column names in that file")


def is_total(row):
    first = next((cell for cell in row if cell not in (None, "")), "")
    return isinstance(first, str) and bool(TOTAL.match(first))


def facts(table):
    """What code worked out about each column, so that the AI does not have to count or add."""
    rows = [row for row in table.rows if not is_total(row)]
    lines = [f"{len(rows)} rows"]
    for i, column in enumerate(table.columns):
        cells = [row[i] for row in rows if row[i] not in (None, "")]
        numbers = [cell for cell in cells if isinstance(cell, (int, float)) and not isinstance(cell, bool)]
        if numbers and len(numbers) == len(cells):
            total = sum(numbers)
            lines.append(f"{column}: {len(cells)} filled, sum {shown(round(total, 4))}, average {shown(round(total / len(numbers), 2))}, "
                         f"lowest {shown(min(numbers))}, highest {shown(max(numbers))}")
        else:
            counted = {}
            for cell in cells:
                counted[shown(cell)] = counted.get(shown(cell), 0) + 1
            line = f"{column}: {len(cells)} filled, {len(counted)} different"
            if 1 < len(counted) <= 8 and len(counted) < len(cells):
                line += " (" + ", ".join(f"{value[:40]} {count}" for value, count in sorted(counted.items(), key=lambda c: -c[1])) + ")"
            lines.append(line)
    return "\n".join(lines)


def as_text(path, check=lambda: None):
    parts = []
    for name, grid in _grids(path, check):
        table = _find_table(name, grid)
        text = f"## Sheet {name}\n"
        if table:
            table.rows = [[as_value(cell, column)[0] for cell, column in zip(row, table.columns)] for row in table.rows]
            text += f"Worked out by code: {facts(table)}\n\n"
        text += "\n".join(" | ".join(shown(cell) for cell in row) for row in grid if any(cell not in (None, "") for cell in row))
        parts.append(text)
    return "\n\n".join(parts)


# ---- changing a table ----
def _column(table, name):
    for i, column in enumerate(table.columns):
        if column.lower() == str(name).strip().lower():
            return i
    raise ValueError(f"there is no column \"{str(name)[:40]}\". The columns are: {', '.join(table.columns)}")


def _order(value):
    if isinstance(value, bool) or value in (None, ""):
        return (3, 0)
    if isinstance(value, (int, float)):
        return (0, value)
    if isinstance(value, (datetime.date, datetime.datetime)):
        return (1, value.isoformat())
    return (2, str(value).lower())


def tidy(table, sort_by="", descending=False, remove_duplicates=False, columns=(), filter_column="", filter_value=""):
    """Returns (a new table, what was done). A total row is left out, because it can be made again."""
    rows, done = [row for row in table.rows if not is_total(row)], []
    if filter_column:
        i, wanted = _column(table, filter_column), shown(as_value(filter_value, filter_column)[0]).lower()
        kept = [row for row in rows if shown(row[i]).lower() == wanted]
        if not kept:
            raise ValueError(f"no row has \"{filter_value[:40]}\" in {filter_column}")
        done.append(f"kept the {len(kept)} rows where {table.columns[i]} is {filter_value}")
        rows = kept
    if remove_duplicates:
        seen, kept = set(), []
        for row in rows:
            key = tuple(shown(cell).lower() for cell in row)
            if key not in seen:
                seen.add(key)
                kept.append(row)
        done.append(f"removed {len(rows) - len(kept)} double rows")
        rows = kept
    if sort_by:
        i = _column(table, sort_by)
        empty = [row for row in rows if _order(row[i])[0] == 3]
        rows = sorted((row for row in rows if _order(row[i])[0] != 3), key=lambda row: _order(row[i]), reverse=descending) + empty
        done.append(f"sorted by {table.columns[i]}" + (", highest first" if descending else ""))
    names = table.columns
    if columns:
        chosen = [_column(table, name) for name in columns]
        rows, names = [[row[i] for i in chosen] for row in rows], [table.columns[i] for i in chosen]
        done.append(f"kept the columns {', '.join(names)}")
    return Table(table.sheet, list(names), rows, 1), done


# ---- writing ----
def _put(cell, value, column, formulas):
    if formulas and is_formula(value):
        cell.value = value
        return
    value, look = as_value(value, column)
    if isinstance(value, str):
        value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value)[:32000]
    cell.value = value
    if isinstance(value, Amount):
        cell.value, look = float(value), value.look
    if isinstance(value, str):
        cell.data_type = "s"  # words that start with = stay words, and are never run
        if re.fullmatch(r"https?://\S{4,1500}", value):
            cell.hyperlink = value
            cell.style = "Hyperlink"
    if look:
        cell.number_format = look


def _style(sheet, columns, rows):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    for i, column in enumerate(columns, 1):
        head = sheet.cell(1, i)
        head.font, head.fill = Font(name="Calibri", size=11, bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E78")
        head.alignment = Alignment(vertical="center", wrap_text=True)
        longest = max([len(column) + 3, *(len(shown(row[i - 1])) + 2 for row in rows[:500])])
        sheet.column_dimensions[get_column_letter(i)].width = min(max(longest, 9), 55)
        for row in range(2, len(rows) + 2):
            sheet.cell(row, i).alignment = Alignment(vertical="top", wrap_text=longest > 55)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(rows) + 1}"


def make(path, table, totals=(), formulas=False):
    """Makes a new Excel file, and reads it back to be sure that it is right."""
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Border, Font, Side
    from openpyxl.utils import get_column_letter
    if not 1 <= len(table.columns) <= MOST_COLUMNS or len({c.lower() for c in table.columns}) != len(table.columns):
        raise ValueError(f"a table needs 1 to {MOST_COLUMNS} columns with different names")
    if not 1 <= len(table.rows) <= MOST_ROWS:
        raise ValueError("the table has no rows" if not table.rows else "the table is too long")
    book = Workbook()
    sheet = book.active
    sheet.title = re.sub(r"[\[\]:*?/\\']", " ", table.sheet).strip()[:31] or "Sheet1"
    sheet.append(table.columns)
    for number, row in enumerate(table.rows, 2):
        for i, (value, column) in enumerate(zip(row, table.columns), 1):
            _put(sheet.cell(number, i), value, column, formulas)
    _style(sheet, table.columns, table.rows)
    last = len(table.rows) + 1
    if totals:
        chosen = {_column(table, name) for name in totals}
        for i in chosen:
            if not any(isinstance(sheet.cell(r, i + 1).value, (int, float)) or sheet.cell(r, i + 1).data_type == "f" for r in range(2, last + 1)):
                raise ValueError(f"the column {table.columns[i]} has no numbers to add up")
            letter, cell = get_column_letter(i + 1), sheet.cell(last + 1, i + 1)
            cell.value, cell.number_format = f"=SUM({letter}2:{letter}{last})", sheet.cell(last, i + 1).number_format
        free = next((i for i in range(len(table.columns)) if i not in chosen), None)
        if free is not None:
            sheet.cell(last + 1, free + 1).value = "Total"
        for i in range(1, len(table.columns) + 1):
            sheet.cell(last + 1, i).font, sheet.cell(last + 1, i).border = Font(name="Calibri", size=11, bold=True), Border(top=Side(style="thin"))
    with open(path, "xb") as file:  # x: only if it is not there yet
        book.save(file)
    wanted = [[cell.value for cell in row] for row in sheet.iter_rows()]
    back = load_workbook(path)
    got = [[_day(cell.value) for cell in row] for row in back.active.iter_rows()]
    if got != [[None if cell == "" else _day(cell) for cell in row] for row in wanted]:
        raise ValueError("the file on the disk is not the same as the table, so please check it")


def _day(value):
    return value.date() if isinstance(value, datetime.datetime) and value.time() == datetime.time() else value


def is_delicate(path):
    """True when saving it again could lose something, such as a chart or a macro."""
    if path.suffix.lower() != ".xlsx":
        return True
    with zipfile.ZipFile(path) as file:
        return any(name.startswith(DELICATE) for name in file.namelist())


def add_rows(path, columns, rows, backup, sheet_name=""):
    """Adds rows under the table in a file that is there. A total row stays last. backup is where a copy of the old file goes."""
    from copy import copy
    from openpyxl import load_workbook
    table = load(path, sheet_name)
    places = [_column(table, name) for name in columns]
    book = load_workbook(path)
    sheet = book[table.sheet]
    end = max(row[0].row for row in sheet.iter_rows() if any(cell.value not in (None, "") for cell in row))
    width = len(table.columns)
    total = [sheet.cell(end, i).value for i in range(1, width + 1)] if end > table.header + 1 and is_total([sheet.cell(end, i).value for i in range(1, width + 1)]) else None
    looks = [copy(sheet.cell(end, i)._style) for i in range(1, width + 1)]
    last = end - 1 if total else end  # the last row of facts
    models = [copy(sheet.cell(last, i)._style) for i in range(1, width + 1)] if last > table.header else None
    for number, row in enumerate(rows, last + 1):
        for i in range(1, width + 1):
            cell = sheet.cell(number, i)
            cell.value = None
            if models:
                cell._style = copy(models[i - 1])
        for i, value in zip(places, row):
            look = sheet.cell(number, i + 1).number_format
            _put(sheet.cell(number, i + 1), value, table.columns[i], False)
            if look != "General" and isinstance(sheet.cell(number, i + 1).value, (int, float)):
                sheet.cell(number, i + 1).number_format = look
    new_last = last + len(rows)
    if total:
        for i, value in enumerate(total, 1):
            if isinstance(value, str) and value.startswith("="):
                value = re.sub(rf"(:\$?[A-Z]{{1,3}}\$?){last}\b", rf"\g<1>{new_last}", value)
            sheet.cell(new_last + 1, i).value, sheet.cell(new_last + 1, i)._style = value, looks[i - 1]
    if sheet.auto_filter.ref:
        sheet.auto_filter.ref = re.sub(rf"(:[A-Z]+){last}$", rf"\g<1>{new_last}", sheet.auto_filter.ref)
    for area in sheet.tables.values():
        area.ref = re.sub(rf"(:[A-Z]+){last}$", rf"\g<1>{new_last}", area.ref)
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, backup)
    new = path.with_name(f"~backflip {path.name}")
    try:
        book.save(new)
        os.replace(new, path)  # all or nothing: a crash never leaves half a file
    finally:
        new.unlink(missing_ok=True)
    after = load(path, table.sheet)
    if len(after.rows) != len(table.rows) + len(rows):
        raise ValueError(f"the file has {len(after.rows)} rows now, which is not what I expected. The old one is {backup}")

"""Writes a report as a Word file, with headings, lists and tables."""
import datetime
import re

from . import sheets

MOST_IN_TABLE = 300


def _clean(text):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)


def _write_bold(paragraph, text):
    for i, piece in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
        if piece:
            paragraph.add_run(piece).bold = i % 2 == 1 or None


def _add_table(document, table):
    from docx.shared import Pt
    grid = document.add_table(rows=1, cols=len(table.columns), style="Light Grid Accent 1")
    rows = [table.columns, *table.rows[:MOST_IN_TABLE]]
    for number, row in enumerate(rows):
        cells = grid.rows[0].cells if number == 0 else grid.add_row().cells
        for cell, value in zip(cells, row):
            run = cell.paragraphs[0].add_run(_clean(sheets.shown(value)))
            run.font.size, run.bold = Pt(9), number == 0
    if len(table.rows) > MOST_IN_TABLE:
        document.add_paragraph(f"The first {MOST_IN_TABLE} of {len(table.rows)} rows.")


def write(path, title, sections, table=None, table_name=""):
    """sections is a list of (heading, text). In a text, lines with "- " are a list and "## " is a small heading."""
    import docx
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm
    document = docx.Document()
    page = document.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin = page.right_margin = page.top_margin = page.bottom_margin = Cm(2)
    document.add_heading(_clean(title), 0)
    today = datetime.date.today()
    document.add_paragraph(f"{today.day} {today:%B %Y}")
    for heading, text in sections:
        document.add_heading(_clean(heading), 1)
        for line in _clean(text).split("\n"):
            line = line.strip()
            if line.startswith("#"):
                document.add_heading(line.lstrip("# "), 2)
            elif re.match(r"[-*•] ", line):
                _write_bold(document.add_paragraph(style="List Bullet"), line[2:].strip())
            elif line:
                _write_bold(document.add_paragraph(), line)
    if table:
        if len(table.columns) > 5:  # a wide table gets a wide page
            wide = document.add_section()
            wide.orientation, wide.page_width, wide.page_height = WD_ORIENT.LANDSCAPE, Cm(29.7), Cm(21)
        document.add_heading(_clean(table_name or "Table"), 1)
        _add_table(document, table)
    with open(path, "xb") as file:  # x: only if it is not there yet
        document.save(file)

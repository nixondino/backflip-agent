"""Reads the text of documents: PDF, Word, Excel, PowerPoint and text files. It only reads, and never runs anything in them."""
import re
import time
import xml.etree.ElementTree as ElementTree
import zipfile

from ..files import is_secret
from ..lessons import holds_secret

PICTURES = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp")
MOST_SCANS = 40  # pages
MOST_BYTES, MOST_UNPACKED, MOST_LETTERS = 60_000_000, 400_000_000, 1_500_000
PART = 12000  # letters that go to the AI at once
LEFT_OUT = "[left out: this looks like a password, code or card number]"


class CannotRead(ValueError):
    """Says in plain words why a document can't be read."""


def _scan(image):
    from .. import ocr
    if not ocr.engine():
        raise CannotRead("it is a picture, and Windows on this PC has no language to read text in pictures")
    return ocr.as_text(image)


def _picture(path, check):
    from PIL import Image, ImageOps
    with Image.open(path) as image:
        return _scan(ImageOps.exif_transpose(image))


def _scanned_page(page):
    """A scanned page is one big picture."""
    pictures = [picture.image for picture in page.images if picture.image]
    if not pictures:
        return ""
    biggest = max(pictures, key=lambda image: image.width * image.height)
    turn = (page.rotation or 0) % 360
    return _scan(biggest.rotate(-turn, expand=True) if turn else biggest)


def _pdf(path, check, pictures=True):
    from pypdf import PdfReader
    pdf = PdfReader(path)
    if pdf.is_encrypted and not pdf.decrypt(""):
        raise CannotRead("it is locked with a password")
    pages, letters, scans = [], 0, 0
    for number, page in enumerate(pdf.pages, 1):
        check()
        text = page.extract_text().strip()
        if not text and pictures and scans < MOST_SCANS:
            text, scans = _scanned_page(page).strip(), scans + 1
        letters += len(text)
        pages.append(f"[Page {number}]\n{text}")
        if letters > MOST_LETTERS:
            break
    if not letters:
        raise CannotRead("its pages are pictures without any text that I can read")
    return "\n\n".join(pages)


def _word(path, check):
    import docx
    from docx.table import Table
    lines = []
    for block in docx.Document(str(path)).iter_inner_content():
        check()
        if isinstance(block, Table):
            lines += [" | ".join(" ".join(cell.text.split()) for cell in row.cells) for row in block.rows]
        else:
            heading = (block.style.name or "").startswith(("Heading", "Title")) if block.style else False
            lines.append(f"# {block.text}" if heading and block.text else block.text)
    return "\n".join(lines)


def _slides(path, check):
    text = []
    with zipfile.ZipFile(path) as file:
        names = [name for name in file.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
        for name in sorted(names, key=lambda n: int(re.search(r"\d+", n)[0])):
            check()
            root = ElementTree.fromstring(file.read(name))
            lines = ["".join(t.text or "" for t in p.iter() if t.tag.endswith("}t")) for p in root.iter() if p.tag.endswith("}p")]
            text.append(f"[Slide {len(text) + 1}]\n" + "\n".join(line for line in lines if line.strip()))
    return "\n\n".join(text)


def _table(path, check):
    from . import sheets
    return sheets.as_text(path, check)


def plain_text(path):
    data = path.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


READERS = {".pdf": _pdf, ".docx": _word, ".pptx": _slides, ".xlsx": _table, ".xlsm": _table, ".csv": _table, ".tsv": _table,
           **dict.fromkeys((".txt", ".md", ".log"), lambda path, check: plain_text(path)), **dict.fromkeys(PICTURES, _picture)}
OLD = {".doc": "Word", ".xls": "Excel", ".ppt": "PowerPoint"}


def check_size(path):
    """A small file can unpack into a huge one, so look before reading."""
    if path.stat().st_size > MOST_BYTES:
        raise CannotRead("it is too big")
    if path.suffix.lower() in (".docx", ".pptx", ".xlsx", ".xlsm"):
        try:
            with zipfile.ZipFile(path) as file:
                if sum(info.file_size for info in file.infolist()) > MOST_UNPACKED:
                    raise CannotRead("it is too big")
        except zipfile.BadZipFile as error:
            raise CannotRead("it is damaged, or locked with a password") from error


def read(path, check=lambda: None, seconds=60, pictures=True):
    """Returns the text. Lines that look like passwords, codes or card numbers are left out. check() can raise to stop.
    pictures means that scanned pages are read too, which takes longer."""
    kind = path.suffix.lower()
    if is_secret(path.name):
        raise CannotRead("its name says that it holds passwords or keys")
    if kind not in READERS:
        raise CannotRead(f"it is an old {OLD[kind]} file. Open it in {OLD[kind]} and save it as {kind}x first" if kind in OLD
                         else f"I can't read {kind or 'that kind of'} files. I read PDF, Word, Excel, PowerPoint and text files, and pictures")
    check_size(path)
    end = time.monotonic() + seconds

    def in_time():
        check()
        if time.monotonic() > end:
            raise CannotRead("it takes too long to read")

    try:
        text = _pdf(path, in_time, pictures) if kind == ".pdf" else READERS[kind](path, in_time)
    except (CannotRead, PermissionError):
        raise
    except Exception as error:  # these libraries fail in many ways on a damaged file
        if type(error).__name__ == "Stopped":
            raise
        raise CannotRead(f"it seems to be damaged ({type(error).__name__})") from error
    text = re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n").replace("\0", ""))[:MOST_LETTERS]
    return "\n".join(LEFT_OUT if holds_secret(line) else line for line in text.split("\n")).strip()


def in_parts(text):
    """Cuts a long text at line ends."""
    parts = []
    while len(text) > PART:
        cut = text.rfind("\n", PART // 2, PART)
        cut = cut if cut > 0 else PART
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    return [*parts, text]


def score(words, name, text):
    """How well a document fits the search words. 0 when one of them is missing."""
    low, title = text.lower(), name.lower()
    counts = [len(re.findall(rf"(?<!\w){re.escape(word)}", low)) + 5 * (word in title) for word in words]
    if not all(counts):
        return 0
    return sum(min(count, 10) for count in counts) + 20 * (len(words) > 1 and " ".join(words) in " ".join(low.split()))


def passage(words, text, size=200):
    """The lines around the first place where the words are."""
    text = " ".join(text.split())
    low = text.lower()
    at = low.find(" ".join(words))
    if at < 0:
        at = min((found.start() for word in words if (found := re.search(rf"(?<!\w){re.escape(word)}", low))), default=0)
    start = max(0, at - size // 3)
    return ("..." if start else "") + text[start:start + size].strip() + ("..." if start + size < len(text) else "")

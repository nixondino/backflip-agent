"""Reads words in a picture with the text reader that is part of Windows. It works on this PC, without the internet.

It is used for apps that do not tell Windows what is on their buttons, and for scanned pages.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

from . import screen
from .windows import ON_WINDOWS

log = logging.getLogger("backflip")
FEW = 8  # with fewer named controls than this, the app hides what it shows
MOST_LINES = 80
_engine, _lock = None, threading.Lock()
# Windows does not let the threads that work with other apps wait for the reader, so it has one of its own.
_own_thread = ThreadPoolExecutor(1, "ocr")


def engine():
    """The reader of Windows, or None if this PC has none."""
    global _engine
    with _lock:
        if _engine is None:
            _engine = False
            try:
                if ON_WINDOWS:
                    _engine = _own_thread.submit(_make_engine).result(30) or False
            except Exception as error:
                log.warning("ocr: not available: %s: %s", type(error).__name__, str(error)[:200])
    return _engine or None


def _make_engine():
    from winrt.windows.media.ocr import OcrEngine
    found = OcrEngine.try_create_from_user_profile_languages()
    if not found and len(languages := OcrEngine.available_recognizer_languages):
        found = OcrEngine.try_create_from_language(languages[0])
    log.info("ocr: %s", found.recognizer_language.language_tag if found else "Windows has no language for it")
    return found


def _recognize(reader, image):
    """Returns a list of lines. A line is a list of (word, (left, top, right, bottom)) in the picture."""
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    pixels = image.convert("RGBA").tobytes("raw", "BGRA")
    bitmap = SoftwareBitmap.create_copy_from_buffer(pixels, BitmapPixelFormat.BGRA8, image.width, image.height)
    lines = []
    for line in reader.recognize_async(bitmap).get().lines:
        words = []
        for word in line.words:
            box = word.bounding_rect
            words.append((word.text, (box.x, box.y, box.x + box.width, box.y + box.height)))
        lines.append(words)
    return lines


def _pieces(words):
    """Splits a line where there is a wide gap, such as between two menus."""
    piece = []
    for text, box in sorted(words, key=lambda w: w[1][0]):
        if piece and box[0] - piece[-1][1][2] > 1.3 * max(box[3] - box[1], 1):
            yield piece
            piece = []
        piece.append((text, box))
    if piece:
        yield piece


def read(image, recognize=_recognize):
    """Returns [(text, (left, top, right, bottom))] in the order of reading, or [] when this PC can't read pictures."""
    reader = engine()
    if not reader:
        return []
    size = max(image.size)
    scale = 2 if size <= 2200 else min(1, 5000 / size)  # small letters are easier to read when they are bigger
    if scale != 1:
        image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS)
    found = []
    for line in _own_thread.submit(recognize, reader, image).result(30):
        for piece in _pieces(line):
            boxes = [box for _, box in piece]
            rect = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
            found.append((" ".join(text for text, _ in piece), tuple(round(side / scale) for side in rect)))
    return found


def as_text(image):
    """The text of a scanned page or a photo."""
    lines, bottom = [], None
    for text, box in read(image):
        if bottom is not None and box[1] < bottom - (box[3] - box[1]) / 2 and lines:
            lines[-1] += f" | {text}"  # the same line, after a wide gap
        else:
            lines.append(text)
        bottom = box[3]
    return "\n".join(lines)


def on_screen(rect, first_id):
    """The words in a part of the screen as controls, so that they can be clicked by number."""
    from .controls import Control
    if not engine():
        return []
    try:
        found = read(screen.capture(rect, 10_000))
    except Exception as error:  # reading is only a help, so it never ends a task
        log.warning("ocr: %s", type(error).__name__)
        return []
    left, top = rect[:2]
    return [Control(first_id + i, "Words", text[:80], (left + box[0], top + box[1], left + box[2], top + box[3]))
            for i, (text, box) in enumerate(found[:MOST_LINES])]

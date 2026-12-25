"""Everyday jobs done directly, without the mouse. Much faster than clicking.

This is a fixed list. The model picks a job and fills in names, and it can never
run a command of its own. Files are only touched inside the folders in config.yaml,
nothing is ever overwritten, and deleting asks first and uses the Recycle Bin.
"""
import ctypes
import logging
import os
import re
import shutil
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

import pyautogui

from .files import SKIPPED_FOLDERS, is_secret
from .lessons import holds_secret
from .safety import _is_card_number
from .windows import ON_WINDOWS

log = logging.getLogger("backflip")
KINDS = ("make_folder", "rename", "move", "delete", "open_file", "write_file", "open_website", "search", "volume")
USES_FILE = ("rename", "move", "delete", "open_file")
SITES = {
    "google": "https://www.google.com/search?q=", "images": "https://www.google.com/search?udm=2&q=",
    "youtube": "https://www.youtube.com/results?search_query=", "maps": "https://www.google.com/maps/search/",
}
# Windows moves these folders when OneDrive is on, so ask it where they are.
WINDOWS_FOLDERS = {"desktop": 0x10, "documents": 0x05, "pictures": 0x27, "music": 0x0D, "videos": 0x0E}
CAN_OPEN = set(".pdf .docx .doc .xlsx .xls .csv .pptx .ppt .txt .md .png .jpg .jpeg .gif .webp .bmp .heic .mp3 .wav .m4a "
               ".flac .mp4 .mkv .mov .avi .zip .rbxl .rbxlx".split())
DOWNLOADS = re.compile(r"\.(exe|msi|msix|bat|cmd|ps1|vbs|js|jar|scr|reg|zip|rar|7z|iso|apk)$", re.IGNORECASE)
RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.IGNORECASE)


def places(folders):
    """The folders it may use, by name: {"desktop": path}."""
    found = {}
    for folder in folders:
        path = Path(os.path.expandvars(os.path.expanduser(folder)))
        number = WINDOWS_FOLDERS.get(path.name.lower())
        if ON_WINDOWS and number and path == Path.home() / path.name:
            text = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, number, None, 0, text) == 0:
                path = Path(text.value)
        if path.is_dir():
            found.setdefault(path.name.lower(), path)
    return found


def recycle(path):
    """Moves a file or folder to the Recycle Bin."""
    if not ON_WINDOWS:
        raise OSError("The Recycle Bin only works on Windows")
    from ctypes import wintypes as w

    class Job(ctypes.Structure):
        _fields_ = [("hwnd", w.HWND), ("what", w.UINT), ("source", w.LPCWSTR), ("target", w.LPCWSTR),
                    ("flags", ctypes.c_ushort), ("aborted", w.BOOL), ("names", w.LPVOID), ("title", w.LPCWSTR)]

    source = ctypes.create_unicode_buffer(str(path) + "\0")  # a list of paths, so it needs two zeros at the end
    # 3 = delete. Flags: keep it in the bin, no progress window, no second question, no error window,
    # but do warn when the file is too big for the bin and would be gone for good.
    job = Job(None, 3, ctypes.cast(source, w.LPCWSTR), None, 0x40 | 0x4 | 0x10 | 0x400 | 0x4000, False, None, None)
    ctypes.windll.shell32.SHFileOperationW(ctypes.byref(job))
    if path.exists():
        raise OSError("Windows did not delete it")


def web_address(text, goal, blocked):
    """Returns (address, True if the owner should be asked first). Raises ValueError for one it never opens."""
    text = text.strip()
    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = (parts.hostname or "").lower()
    if (parts.scheme not in ("http", "https") or parts.username or not re.fullmatch(r"([a-z0-9-]+\.)+[a-z]{2,}", host)
            or re.search(r"\s", text)):
        raise ValueError("that is not a normal web address")
    if any(word.replace(" ", "") in host for word in blocked):
        raise ValueError("that kind of website is on the blocked list")
    if DOWNLOADS.search(parts.path):
        raise ValueError("that address downloads a file")
    # A page or message on the screen could have suggested it, and an address can carry
    # information out. So it has to be a site that the owner named, with nothing added.
    names = host.split(".")[:-1]
    if len(names) > 1 and names[-1] in ("co", "com", "org", "net", "gov", "ac", "edu"):
        names.pop()  # such as example.co.in
    if names[-1] not in ("google", "microsoft", "yahoo", "live"):
        names = names[-1:]  # only these have well-known parts, such as mail.google.com
    said = re.sub(r"[^a-z0-9]", "", goal.lower())
    named = any(len(name) > 2 and name.replace("-", "") in said for name in names)
    added = parts.path.strip("/") or parts.query or parts.fragment or parts.port
    return parts.geturl(), text.lower() not in goal.lower() and (not named or bool(added))


class Commands:
    uses_file = USES_FILE

    def __init__(self, folders, blocked=()):
        self.places, self.blocked = places(folders), [word.lower() for word in blocked]

    def run(self, hands, action, path=None):
        """Does one job. Returns what happened. Raises Refused or Declined like the other actions."""
        hands.switch.check()
        self.hands = hands
        kind = action["action"]
        if kind in self.uses_file:
            self._check_ours(path)
        return f"Checked: {self.safely(hands, kind, lambda: getattr(self, f'_{kind}')(action, path))}"

    def safely(self, hands, kind, job):
        """Runs a job, and says in plain words what went wrong."""
        hands.switch.check()
        self.hands = hands
        try:
            result = job()
        except ValueError as error:
            raise hands.Refused(str(error)) from error
        except FileExistsError as error:
            raise hands.Refused("A file with that name is already there, and I don't replace files. Choose another name") from error
        except PermissionError as error:
            raise hands.Refused("Windows did not allow that. The file may be open in another program") from error
        except OSError as error:
            log.warning("command: %s: %s", kind, type(error).__name__)
            raise hands.Refused("Windows could not do that") from error
        log.info("command: %s worked", kind)
        return result

    # ---- where things are ----
    def _inside(self, path):
        path = path.resolve()
        return any(path.is_relative_to(place.resolve()) for place in self.places.values())

    def _check_ours(self, path):
        if not path or not path.exists():
            raise self.hands.Refused("That file is not there any more. Use find_file again")
        if not self._inside(path) or any(place.resolve().is_relative_to(path.resolve()) for place in self.places.values()):
            raise self.hands.Refused("I only work with files inside your own folders, such as Desktop and Documents")

    def _name(self, name):
        name = name.strip()
        if (not name or len(name) > 120 or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name[0] == "." or name[-1] == "."
                or RESERVED.fullmatch(name)):
            raise ValueError(f'"{name[:40]}" can\'t be used as a name in Windows')
        return name

    def _place(self, text):
        """Finds a folder from words such as "desktop", "documents/School" or "School"."""
        parts = [part.strip() for part in re.split(r"[\\/]+", text.strip()) if part.strip()]
        if not parts or any(part == ".." or ":" in part for part in parts):
            raise ValueError(f"I can't use that place. Start with one of: {', '.join(self.places)}")
        first, rest = self.places.get(parts[0].lower()), parts[1:]
        choices = [first] if first else self._folders_called(parts[0])
        if len(choices) > 1:
            raise ValueError("More than one folder has that name: " + "; ".join(map(self.where, choices[:4]))
                             + ". Ask the owner which one")
        path = choices[0].joinpath(*rest) if choices else None
        if not path or not path.is_dir() or not self._inside(path):
            raise ValueError(f'There is no folder "{text[:60]}" in: {", ".join(self.places)}. It can be made with make_folder')
        return path

    def _folders_called(self, name):
        found = {}
        for place in self.places.values():
            for where, inside, _ in os.walk(place):
                depth = len(Path(where).relative_to(place).parts)
                inside[:] = [d for d in inside if depth < 3 and not d.startswith(".") and d.lower() not in SKIPPED_FOLDERS]
                found.update({(Path(where) / d).resolve(): Path(where) / d for d in inside if d.lower() == name.lower()})
        return list(found.values())

    def where(self, path):
        """A short way to say where something is: Desktop/School."""
        for place in self.places.values():
            if path == place or place in path.parents:
                return "/".join((place.name, *path.relative_to(place).parts))
        return path.name

    # ---- the jobs ----
    def _make_folder(self, action, _):
        path = self._place(action.get("place") or "desktop") / self._name(action["name"])
        if path.exists():
            raise ValueError(f"{self.where(path)} is already there")
        path.mkdir()
        return f"I made the folder {self.where(path)}."

    def _write_file(self, action, _):
        """Makes a new text file. It never changes one that is there."""
        name, text = self._name(action["name"]), action["text"].strip() + "\n"
        table = action.get("for_excel") is True  # only code can set this, for a table it made itself
        if not table and not name.lower().endswith((".txt", ".md")):
            name += ".txt"
        if is_secret(name) or holds_secret(text):
            raise ValueError("I don't write passwords, codes or card numbers in files")
        path = self._place(action.get("place") or "documents") / self._name(name)
        with open(path, "x", encoding="utf-8-sig" if table else "utf-8") as file:  # x: only if it is not there yet
            file.write(text)
        size = f"{text.count(chr(10)) - 1} rows" if table else f"{len(text.split())} words"
        return f"I wrote {self.where(path)}, with {size}."

    def _rename(self, action, path):
        name = self._name(action["name"])
        if path.is_file() and not name.lower().endswith(path.suffix.lower()):
            name += path.suffix  # a file never becomes another kind of file
        new = path.with_name(name)
        if is_secret(name):
            raise ValueError("I don't use names that look like a password file")
        if new.exists() and new.name.lower() != path.name.lower():
            raise ValueError(f"{self.where(new)} is already there, and I don't replace files")
        path.rename(new)
        return f"I renamed {path.name} to {new.name} in {self.where(new.parent)}."

    def _move(self, action, path):
        folder = self._place(action["place"])
        new = folder / path.name
        if folder.resolve().is_relative_to(path.resolve()):
            raise ValueError("A folder can't be moved into itself")
        if new.exists():
            raise ValueError(f"{self.where(new)} is already there, and I don't replace files")
        shutil.move(path, new)
        return f"I moved {path.name} from {self.where(path.parent)} to {self.where(folder)}."

    def _delete(self, action, path):
        what = self.where(path)
        if path.is_dir():
            count = sum(len(files) for _, _, files in os.walk(path))
            what += f"\n(a folder with {count} file{'' if count == 1 else 's'} in it)"
        answer = self.hands.ask(f"I want to move this to the Recycle Bin:\n\n{what}\n\nGo ahead?")
        log.info("asked first: %s", "yes" if answer else "no")
        self.hands.switch.check()
        if not answer:
            raise self.hands.Declined("You said no")
        recycle(path)
        return f"I moved {path.name} to the Recycle Bin."

    def _open_file(self, action, path):
        if path.is_file() and path.suffix.lower() not in CAN_OPEN:
            raise ValueError(f"I don't open {path.suffix or 'this kind of'} files, because they could run something")
        name = path.stem.lower()
        self.hands.open_in_front(lambda: os.startfile(path), lambda window: name in window.title.lower(), path.name)
        return f"{path.name} is open and in front."

    def _browse(self, address):
        from .actions import BROWSERS
        self.hands.open_in_front(lambda: os.startfile(address), lambda window: window.process.lower() in BROWSERS,
                                 "The browser")

    def _open_website(self, action, _):
        address, ask = web_address(action["url"], self.hands.goal, self.blocked)
        if ask and not (self.hands.ask_aloud or self.hands.ask)(f"I want to open this web address:\n\n{address[:300]}\n\nGo ahead?"):
            self.hands.switch.check()
            raise self.hands.Declined("You said no")
        self.hands.switch.check()
        self._browse(address)
        return f"{urlsplit(address).hostname} is open in the browser."

    def _search(self, action, _):
        site, query = action.get("site") or "google", action["query"].strip()
        if _is_card_number(query):
            raise ValueError("I never type card numbers")
        self._browse(SITES[site] + quote_plus(query[:300]))
        return f"The {site.capitalize()} results for \"{query[:80]}\" are open in the browser."

    def _volume(self, action, _):
        # Each press of a volume key changes it by 2.
        if action.get("level") is not None:
            level = round(action["level"])
            pyautogui.press("volumedown", presses=50)
            pyautogui.press("volumeup", presses=round(level / 2))
            return f"I set the volume to {level}."
        up = action["direction"] == "up"
        pyautogui.press("volumeup" if up else "volumedown", presses=5)
        return f"I turned the volume {'up' if up else 'down'} by 10."

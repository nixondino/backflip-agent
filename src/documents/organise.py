"""Sorts the files of one folder into folders inside it. Nothing is deleted or replaced, and it can be undone."""
import datetime
import json
import logging

from ..files import is_secret

log = logging.getLogger("backflip")
KINDS = {
    "PDFs": ".pdf", "Documents": ".doc .docx .txt .md .rtf .odt .epub", "Spreadsheets": ".xls .xlsx .xlsm .csv .tsv .ods",
    "Presentations": ".ppt .pptx .odp", "Pictures": ".png .jpg .jpeg .gif .webp .bmp .heic .svg .tif .tiff .ico .psd",
    "Videos": ".mp4 .mkv .mov .avi .webm .wmv .m4v", "Music and audio": ".mp3 .wav .m4a .flac .ogg .aac .opus",
    "Zip files": ".zip .rar .7z .tar .gz", "Installers": ".exe .msi .msix .appx .msixbundle .apk .iso",
    "3D and games": ".rbxl .rbxlx .rbxm .rbxmx .blend .fbx .obj .stl .glb .gltf",
    "Code": ".py .js .ts .html .css .json .lua .luau .java .c .cpp .cs .ipynb .yaml .yml .xml .sql",
}
FOLDER_OF = {ending: folder for folder, endings in KINDS.items() for ending in endings.split()}
UNFINISHED = {".crdownload", ".part", ".tmp", ".partial", ".download", ".opdownload"}
STAY = {".lnk", ".url", ".ini"}
PROJECT = (".git", ".venv", "package.json", "requirements.txt", "pyproject.toml", ".obsidian", "node_modules")


def loose_files(place):
    """The files that are directly in the folder and may be moved, newest first."""
    files = []
    for path in place.iterdir():
        try:
            if (path.is_file() and not path.is_symlink() and path.suffix.lower() not in UNFINISHED | STAY
                    and not path.name.startswith("~$") and not is_secret(path.name)):
                files.append((path.stat().st_mtime, path))
        except OSError:
            continue
    return [path for _, path in sorted(files, key=lambda f: f[0], reverse=True)]


def check_place(place):
    if any((place / name).exists() for name in PROJECT):
        raise ValueError("that looks like the folder of a program or project, and moving its files could break it")


def plan(files, by):
    """Returns [(file, the name of its new folder)]."""
    if by == "month":
        return [(f, f"{datetime.date.fromtimestamp(f.stat().st_mtime):%Y-%m %B}") for f in files]
    return [(f, FOLDER_OF.get(f.suffix.lower(), "Other files")) for f in files]


def preview(place, moves, left):
    folders = {}
    for path, folder in moves:
        folders.setdefault(folder, []).append(path.name)
    lines = [f"- {folder}: {len(names)} file{'s' * (len(names) != 1)}, such as {names[0][:45]}" for folder, names in sorted(folders.items(), key=lambda f: -len(f[1]))]
    more = [f"... and {len(lines) - 14} more folders"] if len(lines) > 14 else []
    stay = f"\n{left} other files stay where they are." if left else ""
    return (f"I want to sort {len(moves)} file{'s' * (len(moves) != 1)} in {place} into these folders:\n\n" + "\n".join(lines[:14] + more)
            + f"\n{stay}\nNothing is deleted, and \"Undo the sorting\" puts them back.\n\nGo ahead?")


def _free(path, taken):
    new, number = path, 2
    while new.exists() or new in taken:
        new, number = path.with_name(f"{path.stem} ({number}){path.suffix}"), number + 1
    return new


class Undo:
    """Remembers the last sortings, so that they can be put back."""

    def __init__(self, file):
        self.file = file

    def _all(self):
        try:
            return json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _save(self, records):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        new = self.file.with_suffix(".new")
        new.write_text(json.dumps(records[-10:]), encoding="utf-8")
        new.replace(self.file)

    def move(self, place, moves, check):
        """Moves the files. Returns (how many were moved, the names that could not be moved)."""
        targets, taken = [], set()
        for path, folder in moves:
            new = _free(place / folder / path.name, taken)
            taken.add(new)
            targets.append((path, new))
        made = sorted({str(new.parent) for _, new in targets if not new.parent.exists()})
        # Written first, so that it can be undone even when it is stopped halfway.
        self._save([*self._all(), {"place": str(place), "moves": [[str(a), str(b)] for a, b in targets], "made": made}])
        done, failed = 0, []
        for path, new in targets:
            check()
            try:
                new.parent.mkdir(exist_ok=True)
                path.rename(new)
                done += 1
            except OSError as error:
                log.warning("organise: one file was not moved: %s", type(error).__name__)
                failed.append(path.name)
        return done, failed

    def undo(self, check):
        """Puts the files of the last sorting back. Returns (place, how many, how many could not be put back)."""
        from pathlib import Path
        records = self._all()
        if not records:
            raise ValueError("there is no sorting to undo")
        last, done, failed = records[-1], 0, 0
        for old, new in last["moves"]:
            check()
            old, new = Path(old), Path(new)
            if not new.exists():
                failed += not old.exists()  # it was moved or deleted since then
                continue
            if old.exists():
                failed += 1
                continue
            try:
                new.rename(old)
                done += 1
            except OSError:
                failed += 1
        for folder in last["made"]:
            try:
                Path(folder).rmdir()  # only works when it is empty
            except OSError:
                pass
        self._save(records[:-1])
        return Path(last["place"]), done, failed

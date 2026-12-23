"""Finds files by name and puts one on the clipboard, ready to paste into a chat."""
import ctypes
import os
import struct
import time
from pathlib import Path

from .windows import ON_WINDOWS

SECRET_ENDINGS = (".env", ".pem", ".key", ".pfx", ".p12", ".kdbx", ".ppk", ".ovpn", ".wallet")
SECRET_WORDS = ("password", "passwd", "credential", "secret", "private key", "seed phrase", "recovery code", "id_rsa")
SKIPPED_FOLDERS = {"node_modules", "appdata", "__pycache__", "venv", "site-packages", "$recycle.bin"}


def is_secret(name):
    name = name.lower().replace("_", " ").replace("-", " ") if "id_rsa" not in name.lower() else "id_rsa"
    return name.startswith(".") or name.endswith(SECRET_ENDINGS) or any(word in name for word in SECRET_WORDS)


def find(name, folders, limit=8, seconds=6):
    """Returns the files and folders whose name holds every word that was asked for: exact names first, then the newest."""
    words = name.lower().replace(".", " ").replace("_", " ").replace("-", " ").split()
    found, seen, deadline = [], set(), time.monotonic() + seconds
    for folder in folders:
        for where, inside, names in os.walk(os.path.expandvars(os.path.expanduser(folder))):
            inside[:] = [d for d in inside if not d.startswith(".") and d.lower() not in SKIPPED_FOLDERS]
            for file in names + inside:
                path = Path(where) / file
                if words and all(w in file.lower() for w in words) and not is_secret(file) and path not in seen:
                    seen.add(path)
                    try:
                        found.append((file.lower() == name.strip().lower(), path.stat().st_mtime, path))
                    except OSError:
                        continue
            if time.monotonic() > deadline:
                break
    return [path for *_, path in sorted(found, reverse=True)[:limit]]


def drop_list(path):
    """The bytes Windows uses to describe a copied file."""
    return struct.pack("<IiiII", 20, 0, 0, 0, 1) + (str(path) + "\0\0").encode("utf-16-le")


def copy_file(path):
    """Does what Ctrl+C does on a file in File Explorer."""
    if not ON_WINDOWS:
        raise OSError("Copying files only works on Windows")
    from ctypes import wintypes as w
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GlobalAlloc.restype, kernel32.GlobalAlloc.argtypes = w.HGLOBAL, [w.UINT, ctypes.c_size_t]
    kernel32.GlobalLock.restype, kernel32.GlobalLock.argtypes = w.LPVOID, [w.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [w.HGLOBAL]
    kernel32.GlobalFree.argtypes = [w.HGLOBAL]
    user32.OpenClipboard.argtypes = [w.HWND]
    user32.SetClipboardData.restype, user32.SetClipboardData.argtypes = w.HANDLE, [w.UINT, w.HANDLE]

    data = drop_list(path)
    memory = kernel32.GlobalAlloc(0x42, len(data))  # movable, and zeroed
    ctypes.memmove(kernel32.GlobalLock(memory), data, len(data))
    kernel32.GlobalUnlock(memory)
    for _ in range(10):  # another program may be using the clipboard
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        kernel32.GlobalFree(memory)
        raise OSError("The clipboard is busy")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(15, memory):  # 15 = a list of files. Windows owns the memory from here
            kernel32.GlobalFree(memory)
            raise OSError("Windows did not accept the file")
    finally:
        user32.CloseClipboard()

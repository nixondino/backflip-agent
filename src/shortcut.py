"""Puts a Backflip shortcut on the desktop. It opens Backflip.pyw with no command window."""
import sys
from pathlib import Path

from comtypes.client import CreateObject

from .config import ICON, ROOT


def make():
    shell = CreateObject("WScript.Shell")
    path = Path(shell.SpecialFolders("Desktop")) / "Backflip.lnk"
    from comtypes.gen.IWshRuntimeLibrary import IWshShortcut  # comtypes makes this when it opens the shell
    link = shell.CreateShortcut(str(path)).QueryInterface(IWshShortcut)
    link.TargetPath = str(Path(sys.executable).with_name("pythonw.exe"))
    link.Arguments = "Backflip.pyw"
    link.WorkingDirectory = str(ROOT)
    link.IconLocation = str(ICON)
    link.Description = "Backflip"
    link.Save()
    return path


if __name__ == "__main__":
    print(f"Made {make()}")

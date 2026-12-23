"""Finds the apps in the Start menu, so that any of them can be opened by name."""
import os
from pathlib import Path

from .windows import ON_WINDOWS

# These could run commands or remove things, so the agent is not offered them.
LEFT_OUT = ("powershell", "command prompt", "terminal", "registry", "uninstall", "run", "git bash", "git cmd",
            "administrative", "recovery", "idle", "python", "readme", "help", "website", "documentation", "manual",
            "backflip")


def start_menu(folders=None):
    """Returns {name: shortcut}."""
    if folders is None:
        if not ON_WINDOWS:
            return {}
        folders = [Path(os.environ[v]) / "Microsoft/Windows/Start Menu/Programs" for v in ("ProgramData", "APPDATA")]
    found = {}
    for folder in folders:
        for link in Path(folder).rglob("*.lnk"):
            name = link.stem.lower()
            words = f" {name} "
            if not any(f" {bad} " in words or (" " in bad and bad in name) for bad in LEFT_OUT) \
                    and not name.startswith(("uninstall", "python", "windows powershell")):
                found.setdefault(name, str(link))
    return dict(sorted(found.items())[:120])

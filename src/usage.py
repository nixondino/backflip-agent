"""Counts AI requests per day, because the free tiers have daily limits."""
import json
import threading
from datetime import date

from .config import ROOT


class Usage:
    def __init__(self, path=ROOT / "logs" / "usage.json"):
        self.path, self._lock = path, threading.Lock()

    def _today(self):
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        return saved["counts"] if saved.get("day") == str(date.today()) else {}

    def count(self, name):
        with self._lock:
            counts = self._today()
            counts[name] = counts.get(name, 0) + 1
            self.path.write_text(json.dumps({"day": str(date.today()), "counts": counts}), encoding="utf-8")

    def text(self):
        counts = self._today()
        return "AI requests today: " + (", ".join(f"{n} {c}" for n, c in counts.items()) or "0")

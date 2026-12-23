"""How many free AI requests are left today, for each model.

Groq says in every answer how many are left. Google does not, so for Gemini this
counts our own requests and takes them off the daily limit. That is an estimate:
other programs that use the same key are not counted.
"""
import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from .config import ROOT


def _sunday(year, month, number):
    first = datetime(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (number - 1))


def _pacific(now):
    """The time in California, where Google's day starts. Windows has no time zone list for Python."""
    here = datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None)
    summer = _sunday(here.year, 3, 2) + timedelta(hours=10) <= here < _sunday(here.year, 11, 1) + timedelta(hours=9)
    return here - timedelta(hours=7 if summer else 8)


def _seconds(text):
    """Reads times such as 2m59.56s or 1h3m."""
    return sum(float(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1, "ms": 0.001}[unit]
               for n, unit in re.findall(r"([\d.]+)(ms|[dhms])", text or ""))


def _number(text):
    return int(text) if str(text or "").isdigit() else None


class Usage:
    def __init__(self, config, path=ROOT / "logs" / "usage.json", now=time.time):
        self.path, self.now, self._lock = path, now, threading.Lock()
        ai, self.limits = config["ai"], config["ai"]["daily_limits"]
        self.gemini = [*ai["gemini"]["models"], *filter(None, [ai["gemini"].get("smart")])]
        self.names = {model: "Gemini " * (model == self.gemini[0]) + model.split("-")[1] for model in self.gemini}
        self.names.update({model: "Groq" for model in ai["groq"]["models"]})
        self.names.update({config["voice"]["model"]: "voice", config["research"]["model"]: "search"})

    def _load(self):
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        day = str(_pacific(self.now()).date())
        return {"day": day, "gemini": saved.get("gemini", {}) if saved.get("day") == day else {},
                "groq": saved.get("groq", {})}

    def count(self, model, headers=None, limit=None, used_up=False):
        """Call it with only the model for each request, then again with what the answer said."""
        with self._lock:
            saved = self._load()
            if model in self.gemini:
                known = saved["gemini"].setdefault(model, {"used": 0, "limit": self.limits.get(model)})
                known["limit"] = _number(limit) or known["limit"]
                if used_up:
                    known["used"] = max(known["used"], known["limit"] or 0)
                    known["used_up"] = True
                else:
                    known["used"] += 1
                    known["used_up"] = False
            elif headers and _number(headers.get("x-ratelimit-remaining-requests")) is not None:
                saved["groq"][model] = {"left": _number(headers["x-ratelimit-remaining-requests"]),
                                        "limit": _number(headers.get("x-ratelimit-limit-requests")),
                                        "full_at": self.now() + _seconds(headers.get("x-ratelimit-reset-requests"))}
            else:
                return
            self.path.write_text(json.dumps(saved), encoding="utf-8")

    def left(self, model):
        """(how many are left or None, True if that is an estimate)"""
        with self._lock:
            saved = self._load()
        if model in self.gemini:
            known = saved["gemini"].get(model, {"used": 0, "limit": self.limits.get(model)})
            if known.get("used_up"):
                return 0, False
            # Google has not refused yet, so there may be a few more than we think.
            return max(1, known["limit"] - known["used"]) if known["limit"] else None, True
        known = saved["groq"].get(model)
        if not known:
            return self.limits.get(model), True
        return known["limit"] if known["limit"] and self.now() >= known["full_at"] else known["left"], False

    def text(self):
        def show(models):
            parts = []
            for model in models:
                number, estimate = self.left(model)
                number = "?" if number is None else f"about {number}" if estimate else number
                parts.append(f"{self.names[model]}: {number}")
            return "  ·  ".join(parts)

        here = _pacific(self.now())
        midnight = datetime.combine(here.date() + timedelta(days=1), datetime.min.time())
        reset = datetime.fromtimestamp(self.now() + (midnight - here).total_seconds() + 30)
        clock = reset.strftime("%I:%M %p").lstrip("0")
        others = [model for model in self.names if model not in self.gemini]
        return (f"Free requests left today:  {show(self.gemini)}  (full again at {clock})\n"
                f"Backup, voice and search:  {show(others)}")

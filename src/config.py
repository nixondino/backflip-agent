"""Loads config.yaml, the .env keys and the log file."""
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import yaml
from dotenv import load_dotenv

# As Backflip.exe, the settings, keys, logs and notes are in the folder the program is in.
FROZEN = getattr(sys, "frozen", False)
ROOT = Path(sys.executable if FROZEN else Path(__file__).resolve().parent).resolve().parent
ICON = Path(getattr(sys, "_MEIPASS", ROOT)) / "assets" / "backflip.ico"


def load_config(path=ROOT / "config.yaml"):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def keys_present():
    """Says which keys exist, without ever returning their values."""
    load_dotenv(ROOT / ".env")
    return {name: bool(os.getenv(f"{name.upper()}_API_KEY")) for name in ("gemini", "groq")}


def setup_logging():
    (ROOT / "logs").mkdir(exist_ok=True)
    handler = RotatingFileHandler(
        ROOT / "logs" / "backflip.log", maxBytes=500_000, backupCount=2, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger = logging.getLogger("backflip")
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    return logger

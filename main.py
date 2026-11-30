"""Insta Manager – Einstiegspunkt.

Start:  python main.py
"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

# Projektordner in den Suchpfad aufnehmen, damit `python main.py` von überall funktioniert.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.config import LOG_DIR, LOG_FILE, ensure_directories  # noqa: E402


def setup_logging() -> None:
    ensure_directories()
    handler = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


def main() -> int:
    setup_logging()
    try:
        import customtkinter  # noqa: F401
    except ImportError:
        print("customtkinter fehlt. Bitte ausführen: pip install -r requirements.txt")
        return 1
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print("tkinter fehlt. Linux: sudo apt install python3-tk")
        return 1

    from gui.app import run
    try:
        run()
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("Unbehandelter Fehler")
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())

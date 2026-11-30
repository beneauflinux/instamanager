"""Verwaltung der Ausnahmeliste (Whitelist).

Die SQLite-Datenbank ist die maßgebliche Quelle. Zusätzlich wird die Liste nach jeder
Änderung als `data/whitelist.json` gespiegelt. Beim Start werden Einträge aus der JSON-Datei
in die Datenbank übernommen (Vereinigungsmenge) – so geht ein geschützter Account nie
versehentlich verloren, und die Datei kann bei Bedarf von Hand ergänzt werden.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from core.config import WHITELIST_JSON
from core.utils import normalize_username, split_usernames
from database.database import Database

log = logging.getLogger(__name__)


class WhitelistManager:
    def __init__(self, db: Database, json_path: str | Path = WHITELIST_JSON):
        self.db = db
        self.json_path = Path(json_path)
        self._merge_from_json()
        self._write_json()

    # ------------------------------------------------------------------ Abfragen
    def all(self) -> list[str]:
        return self.db.list_whitelist()

    def snapshot(self) -> set[str]:
        return set(self.db.list_whitelist())

    def is_protected(self, username: str) -> bool:
        """Frische Prüfung direkt gegen die Datenbank (Groß-/Kleinschreibung egal)."""
        name = normalize_username(username)
        return bool(name) and self.db.is_whitelisted(name)

    # ------------------------------------------------------------------ Änderungen
    def add(self, text: str) -> tuple[list[str], list[str], list[str]]:
        """Fügt einen oder mehrere Benutzernamen hinzu.

        Rückgabe: (neu hinzugefügt, bereits vorhanden, ungültige Eingaben)
        """
        valid, invalid = split_usernames(text)
        added: list[str] = []
        existing: list[str] = []
        for name in valid:
            (added if self.db.add_whitelist(name) else existing).append(name)
        self._write_json()
        return added, existing, invalid

    def remove(self, usernames) -> int:
        removed = 0
        for raw in usernames:
            name = normalize_username(raw)
            if name and self.db.remove_whitelist(name):
                removed += 1
        self._write_json()
        return removed

    # ------------------------------------------------------------------ JSON-Spiegel
    def _merge_from_json(self) -> None:
        if not self.json_path.exists():
            return
        try:
            raw = json.loads(self.json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("whitelist.json ist nicht lesbar (%s) – wird als .corrupt gesichert.", exc)
            try:
                self.json_path.replace(self.json_path.with_suffix(".json.corrupt"))
            except OSError:
                pass
            return
        names = raw.get("usernames", []) if isinstance(raw, dict) else raw
        if not isinstance(names, list):
            return
        for entry in names:
            name = normalize_username(entry)
            if name:
                self.db.add_whitelist(name)

    def _write_json(self) -> None:
        payload = {"version": 1, "usernames": self.db.list_whitelist()}
        try:
            self.json_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.json_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.json_path)
        except OSError as exc:
            log.error("whitelist.json konnte nicht geschrieben werden: %s", exc)

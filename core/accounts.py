"""Account-Verwaltung: Anlegen, Umbenennen, Entfernen und Profilordner.

Jeder Account besitzt eine stabile ID. Der Playwright-Browser-Speicher liegt unter
`profiles/<id>/` und bleibt beim Entfernen aus der Liste absichtlich erhalten.
"""
from __future__ import annotations

import logging
import re
import secrets
from pathlib import Path

from core.config import PROFILES_DIR
from core.errors import AccountError
from core.utils import normalize_username
from database.database import Database

log = logging.getLogger(__name__)

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]")


def safe_account_id(account_id: str) -> str:
    """Macht eine Account-ID zu einem sicheren Ordnernamen."""
    return _SAFE_ID_RE.sub("_", str(account_id))


def profile_dir(account_id: str, profiles_root: str | Path = PROFILES_DIR) -> Path:
    return Path(profiles_root) / safe_account_id(account_id)


def account_label(account: dict | None) -> str:
    if not account:
        return "Kein Account ausgewählt"
    username = (account.get("username") or "").strip()
    if username:
        return f"@{username}"
    display = (account.get("display_name") or "").strip()
    return display or "Neuer Account"


def new_account_id() -> str:
    return secrets.token_hex(8)


class AccountManager:
    def __init__(self, db: Database, profiles_root: str | Path = PROFILES_DIR):
        self.db = db
        self.profiles_root = Path(profiles_root)

    # ------------------------------------------------------------------ Lesen
    def list(self) -> list[dict]:
        return self.db.list_accounts()

    def get(self, account_id: str | None) -> dict | None:
        return self.db.get_account(account_id) if account_id else None

    def label(self, account: dict | None) -> str:
        return account_label(account)

    # ------------------------------------------------------------------ Ändern
    def add(self) -> dict:
        """Legt einen leeren Account an. Der Benutzername wird nach dem Login erkannt."""
        number = len(self.db.list_accounts()) + 1
        account_id = new_account_id()
        created = self.db.add_account(
            account_id,
            username="",
            display_name=f"Account {number}",
        )
        if not created:
            raise AccountError("Der Account konnte nicht angelegt werden.")
        profile_dir(account_id, self.profiles_root).mkdir(parents=True, exist_ok=True)
        account = self.db.get_account(account_id)
        if account is None:
            raise AccountError("Der Account konnte nicht angelegt werden.")
        return account

    def rename(self, account_id: str, raw_username: str) -> dict:
        """Setzt den Instagram-Benutzernamen (ohne @)."""
        name = normalize_username(raw_username)
        if not name:
            raise AccountError(
                "Bitte einen gültigen Instagram-Benutzernamen eingeben "
                "(1–30 Zeichen: Buchstaben, Zahlen, Punkt, Unterstrich)."
            )
        return self.db.update_account(account_id, username=name, display_name=name)

    def set_detected_username(self, account_id: str, raw_username: str) -> bool:
        """Übernimmt einen im Browser erkannten Namen nur, solange noch keiner gespeichert ist."""
        name = normalize_username(raw_username)
        if not name:
            return False
        try:
            changed = self.db.set_username_if_empty(account_id, name)
        except AccountError as exc:
            log.warning("Erkannter Username konnte nicht übernommen werden: %s", exc.message)
            return False
        if changed:
            log.info("Username für Account %s erkannt.", account_id)
        return changed

    def remove(self, account_id: str) -> None:
        """Entfernt den Account und seine Statistik. Der Browser-Speicher bleibt erhalten."""
        self.db.delete_account(account_id)

    def touch(self, account_id: str) -> None:
        self.db.touch_account(account_id)

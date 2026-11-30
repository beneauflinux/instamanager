"""Einmaliger Import der beiden alten Programme.

Importiert:
  * `InstagramAccountManager/accounts.json` (Account-Namen und IDs)
  * die Follower-Datenbank des alten Follower-Managers (einem Account zugeordnet)
  * die alte Whitelist

Die alten Ordner werden ausschließlich lesend geöffnet und nie verändert.
Zusätzlich können die im Klartext gespeicherten Instagram-Cookies der alten
Qt-Profile in ein Playwright-Profil übernommen werden. Cookie-Werte werden
niemals protokolliert.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.config import (APP_DIR, DEFAULT_SETTINGS, LEGACY_ACCOUNTS_JSON, LEGACY_DB_PATH,
                         LEGACY_PROFILES_DIR, LEGACY_WHITELIST_JSON)
from core.utils import normalize_username, now_iso
from database.database import Database

log = logging.getLogger(__name__)

MIGRATION_KEY = "legacy_import_v1"
SESSION_KEY = "legacy_session_imported"
_CHROME_EPOCH_OFFSET = 11_644_473_600  # Sekunden zwischen 1601-01-01 und 1970-01-01
_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]")


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _connect_readonly(path: Path) -> sqlite3.Connection | None:
    if not path.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        return con
    except sqlite3.Error as exc:
        log.warning("Alte Datenbank konnte nicht geöffnet werden: %s", exc)
        return None


def _tables(con: sqlite3.Connection) -> set[str]:
    return {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def migrate_legacy_data(db: Database, root: str | Path = APP_DIR) -> dict:
    """Importiert die alten Daten genau einmal. Gibt eine kurze Statistik zurück."""
    base = Path(root)
    if db.get_meta(MIGRATION_KEY):
        return {"already_done": True}

    accounts_json = base / "InstagramAccountManager" / "accounts.json"
    legacy_profiles = base / "InstagramAccountManager" / "profiles"
    legacy_db = base / "instagram_manager" / "data" / "instagram_manager.db"
    legacy_whitelist_json = base / "instagram_manager" / "data" / "whitelist.json"

    report = {"accounts": 0, "relationships": 0, "whitelist": 0,
              "sync_rows": 0, "action_rows": 0, "target": None, "already_done": False}

    # ---------------------------------------------------------------- Accounts
    imported: list[dict] = []
    raw_accounts = _read_json(accounts_json)
    if isinstance(raw_accounts, list):
        for index, item in enumerate(raw_accounts, start=1):
            if not isinstance(item, dict):
                continue
            account_id = str(item.get("id") or "").strip()
            if not account_id:
                continue
            raw_name = str(item.get("name") or "").strip()
            username = normalize_username(raw_name) or ""
            display = raw_name if raw_name else f"Account {index}"
            if db.add_account(account_id, username=username, display_name=display):
                report["accounts"] += 1
            account = db.get_account(account_id)
            if account:
                imported.append(account)
    if not imported and accounts_json.exists():
        log.warning("accounts.json enthielt keine importierbaren Accounts.")

    # ---------------------------------------------------------------- alte Follower-DB
    own_username: str | None = None
    imported_settings: dict = {}
    con = _connect_readonly(legacy_db)
    if con is not None:
        try:
            tables = _tables(con)
            if "settings" in tables:
                for row in con.execute("SELECT key, value FROM settings"):
                    try:
                        value = json.loads(row["value"])
                    except json.JSONDecodeError:
                        continue
                    if row["key"] == "own_username":
                        own_username = normalize_username(value)
                    elif row["key"] in DEFAULT_SETTINGS:
                        imported_settings[row["key"]] = value

            target = db.find_account_by_username(own_username) if own_username else None
            if target is None and imported:
                target = imported[0]
            if target is None:
                fallback_id = "legacy_primary"
                db.add_account(fallback_id, username=own_username or "",
                               display_name=own_username or "Hauptaccount")
                target = db.get_account(fallback_id)
            if target is not None:
                report["target"] = target["id"]

                # Follower / Following
                if "relationships" in tables:
                    followers: list[str] = []
                    following: list[str] = []
                    for row in con.execute("SELECT list_type, username FROM relationships"):
                        name = normalize_username(row["username"])
                        if not name:
                            continue
                        if row["list_type"] == "followers":
                            followers.append(name)
                        elif row["list_type"] == "following":
                            following.append(name)
                    if followers or following:
                        db.replace_relationships(target["id"], followers, following)
                        report["relationships"] = len(followers) + len(following)

                # Vergleichsergebnisse
                if "comparison_results" in tables:
                    buckets = {"mutual": [], "not_following_back": [], "fans": []}
                    for row in con.execute("SELECT category, username FROM comparison_results"):
                        name = normalize_username(row["username"])
                        if name and row["category"] in buckets:
                            buckets[row["category"]].append(name)
                    if any(buckets.values()):
                        db.replace_comparison(target["id"], buckets["mutual"],
                                              buckets["not_following_back"], buckets["fans"])

                # Synchronisierungsverlauf
                if "sync_history" in tables:
                    for row in con.execute(
                            "SELECT created_at, ts, source, followers_count, following_count, "
                            "followers_expected, following_expected, complete, note "
                            "FROM sync_history ORDER BY id"):
                        db.add_sync(
                            target["id"], row["source"], row["followers_count"],
                            row["following_count"], row["followers_expected"],
                            row["following_expected"], bool(row["complete"]),
                            row["note"] or "", created_at=row["created_at"], ts=row["ts"],
                        )
                        report["sync_rows"] += 1

                # Aktionsprotokoll (im alten Programm meist leer)
                if "action_log" in tables:
                    for row in con.execute(
                            "SELECT created_at, ts, action, username, status, details "
                            "FROM action_log ORDER BY id"):
                        db.log_action(
                            target["id"], row["action"], row["username"], row["status"],
                            row["details"] or "", created_at=row["created_at"], ts=row["ts"],
                        )
                        report["action_rows"] += 1

            # Ausnahmeliste
            if "whitelist" in tables:
                for row in con.execute("SELECT username FROM whitelist"):
                    name = normalize_username(row["username"])
                    if name and db.add_whitelist(name):
                        report["whitelist"] += 1
        except sqlite3.Error as exc:
            log.warning("Import der alten Follower-Datenbank unvollständig: %s", exc)
        finally:
            con.close()

    if imported_settings:
        db.set_settings(imported_settings)

    # Alte whitelist.json zusätzlich übernehmen (Vereinigungsmenge)
    raw_whitelist = _read_json(legacy_whitelist_json)
    names = raw_whitelist.get("usernames", []) if isinstance(raw_whitelist, dict) else raw_whitelist
    if isinstance(names, list):
        for entry in names:
            name = normalize_username(entry)
            if name and db.add_whitelist(name):
                report["whitelist"] += 1

    db.set_meta(MIGRATION_KEY, now_iso())
    log.info("Legacy-Import: %s Accounts, %s Beziehungen, %s Sync-Einträge.",
             report["accounts"], report["relationships"], report["sync_rows"])
    return report


# ---------------------------------------------------------------------- Sessions

def _safe_id(account_id: str) -> str:
    return _SAFE_ID_RE.sub("_", str(account_id))


def legacy_cookie_db(account_id: str, root: str | Path = APP_DIR) -> Path:
    base = Path(root)
    return base / "InstagramAccountManager" / "profiles" / _safe_id(account_id) / "storage" / "Cookies"


def _chrome_time_to_unix(value: int) -> float | None:
    """Wandelt Chromium-Zeit (Mikrosekunden seit 1601) in Unix-Sekunden um."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return number / 1_000_000 - _CHROME_EPOCH_OFFSET


def read_legacy_cookies(account_id: str, root: str | Path = APP_DIR) -> list[dict]:
    """Liest die Instagram-Cookies aus einem alten Qt-Profil (nur lesend)."""
    path = legacy_cookie_db(account_id, root)
    con = _connect_readonly(path)
    if con is None:
        return []
    try:
        if "cookies" not in _tables(con):
            return []
        cols = _columns(con, "cookies")
        if "name" not in cols or "host_key" not in cols:
            return []
        select_cols = [c for c in (
            "host_key", "name", "value", "path", "expires_utc", "is_secure", "is_httponly"
        ) if c in cols]
        rows = con.execute(
            f"SELECT {', '.join(select_cols)} FROM cookies "
            "WHERE host_key LIKE '%instagram.com'"
        ).fetchall()
    except sqlite3.Error as exc:
        log.warning("Alte Cookies konnten nicht gelesen werden: %s", exc)
        return []
    finally:
        con.close()

    cookies: list[dict] = []
    now = time.time()
    for row in rows:
        name = str(row["name"] or "").strip()
        value = row["value"] if "value" in cols else None
        if not name or not value:
            continue  # verschlüsselte oder leere Werte nicht übernehmen
        host = str(row["host_key"] or "").strip()
        if not host or "instagram.com" not in host:
            continue
        cookie = {
            "name": name,
            "value": str(value),
            "domain": host,
            "path": str(row["path"] or "/") if "path" in cols else "/",
            "secure": bool(row["is_secure"]) if "is_secure" in cols else True,
            "httpOnly": bool(row["is_httponly"]) if "is_httponly" in cols else True,
        }
        expires = _chrome_time_to_unix(row["expires_utc"]) if "expires_utc" in cols else None
        if expires is not None:
            if expires <= now:
                continue
            cookie["expires"] = expires
        else:
            cookie["expires"] = -1
        cookies.append(cookie)
    return cookies


def inject_session_cookies(db: Database, account_id: str, context,
                           root: str | Path = APP_DIR) -> int:
    """Übernimmt die alten Cookies einmalig in einen Playwright-Kontext.

    Gibt die Anzahl übernommener Cookies zurück. Die Werte werden nicht geloggt.
    """
    key = f"{SESSION_KEY}:{account_id}"
    if db.get_meta(key):
        return 0
    cookies = read_legacy_cookies(account_id, root)
    if cookies:
        context.add_cookies(cookies)
    db.set_meta(key, now_iso())
    if cookies:
        log.info("Alte Browser-Session für Account %s übernommen (%d Cookies).",
                 account_id, len(cookies))
    return len(cookies)

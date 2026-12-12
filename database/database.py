"""SQLite-Datenbank: Accounts, Einstellungen, Ausnahmeliste, Listen, Vergleich und Protokoll.

Die Verbindung wird threadsicher über ein RLock geteilt, weil GUI-Thread und
Browser-Worker-Thread beide auf die Datenbank zugreifen.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from core.config import DB_PATH, DEFAULT_SETTINGS, clamp_setting
from core.errors import AccountError
from core.utils import normalize_username, now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS accounts (
    id            TEXT PRIMARY KEY,
    username      TEXT NOT NULL DEFAULT '',
    display_name  TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    last_opened_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_username
    ON accounts (lower(username)) WHERE username <> '';
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS whitelist (
    username TEXT PRIMARY KEY,
    note     TEXT,
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS relationships (
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    list_type  TEXT NOT NULL CHECK (list_type IN ('followers', 'following')),
    username   TEXT NOT NULL,
    PRIMARY KEY (account_id, list_type, username)
);
CREATE INDEX IF NOT EXISTS idx_relationships_account
    ON relationships (account_id, list_type);
CREATE TABLE IF NOT EXISTS comparison_results (
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    category   TEXT NOT NULL CHECK (category IN ('mutual', 'not_following_back', 'fans')),
    username   TEXT NOT NULL,
    PRIMARY KEY (account_id, category, username)
);
CREATE TABLE IF NOT EXISTS sync_history (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id         TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    created_at         TEXT NOT NULL,
    ts                 REAL NOT NULL,
    source             TEXT NOT NULL,
    followers_count    INTEGER NOT NULL,
    following_count    INTEGER NOT NULL,
    followers_expected INTEGER,
    following_expected INTEGER,
    complete           INTEGER NOT NULL,
    note               TEXT
);
CREATE INDEX IF NOT EXISTS idx_sync_history_account
    ON sync_history (account_id, id DESC);
CREATE TABLE IF NOT EXISTS action_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    ts         REAL NOT NULL,
    action     TEXT NOT NULL,
    username   TEXT,
    status     TEXT NOT NULL,
    details    TEXT
);
CREATE INDEX IF NOT EXISTS idx_action_log_account_ts
    ON action_log (account_id, ts);
CREATE TABLE IF NOT EXISTS relationship_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    ts         REAL NOT NULL,
    list_type  TEXT NOT NULL CHECK (list_type IN ('followers', 'following')),
    direction  TEXT NOT NULL CHECK (direction IN ('gained', 'lost')),
    username   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_relationship_events_account
    ON relationship_events (account_id, id DESC);
"""

LIST_TYPES = ("followers", "following")
CATEGORIES = ("mutual", "not_following_back", "fans")

# Ereignisse im Beziehungsverlauf: Schlüssel -> (Liste, Richtung).
HISTORY_KINDS = {
    "followers_lost": ("followers", "lost"),      # hat dir entfolgt
    "followers_gained": ("followers", "gained"),  # neuer Follower
    "following_lost": ("following", "lost"),      # du folgst nicht mehr
    "following_gained": ("following", "gained"),  # du folgst jetzt
}


class Database:
    def __init__(self, path: str | Path = DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    @contextmanager
    def _tx(self):
        """Transaktion mit automatischem Commit bzw. Rollback."""
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def _query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def integrity_check(self) -> str:
        """SQLite-Integritätsprüfung ("ok" oder eine Fehlerbeschreibung)."""
        rows = self._query("PRAGMA integrity_check")
        return str(rows[0][0]) if rows else "unbekannt"

    def table_names(self) -> set[str]:
        return {row["name"] for row in self._query(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}

    def stats(self) -> dict:
        """Kurze Inhaltsstatistik für die Diagnose-Ansicht."""
        def count(table: str) -> int:
            return int(self._query(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"])

        accounts = self.list_accounts()
        return {
            "accounts": len(accounts),
            "usernames": sum(1 for a in accounts if (a.get("username") or "").strip()),
            "relationships": count("relationships"),
            "syncs": count("sync_history"),
            "actions": count("action_log"),
            "events": count("relationship_events"),
        }

    # ------------------------------------------------------------------ Meta
    def get_meta(self, key: str) -> str | None:
        rows = self._query("SELECT value FROM meta WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def set_meta(self, key: str, value: str) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    # ------------------------------------------------------------------ Accounts
    def list_accounts(self) -> list[dict]:
        return [dict(r) for r in self._query("SELECT * FROM accounts ORDER BY rowid")]

    def count_accounts(self) -> int:
        return len(self._query("SELECT 1 FROM accounts"))

    def get_account(self, account_id: str | None) -> dict | None:
        if not account_id:
            return None
        rows = self._query("SELECT * FROM accounts WHERE id = ?", (account_id,))
        return dict(rows[0]) if rows else None

    def find_account_by_username(self, username: str | None) -> dict | None:
        name = normalize_username(username)
        if not name:
            return None
        rows = self._query("SELECT * FROM accounts WHERE lower(username) = ?", (name,))
        return dict(rows[0]) if rows else None

    def add_account(self, account_id: str, username: str = "",
                    display_name: str = "", created_at: str | None = None) -> bool:
        """Legt einen Account an. False, wenn ID oder Username schon existieren."""
        name = normalize_username(username) or ""
        display = (display_name or name or "").strip()
        try:
            with self._tx() as conn:
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO accounts(id, username, display_name, created_at) "
                    "VALUES(?, ?, ?, ?)",
                    (account_id, name, display, created_at or now_iso()),
                )
                return cursor.rowcount > 0
        except sqlite3.IntegrityError:
            return False

    def update_account(self, account_id: str, username: str | None = None,
                       display_name: str | None = None) -> dict:
        account = self.get_account(account_id)
        if account is None:
            raise AccountError("Der Account wurde nicht gefunden.")

        fields: list[str] = []
        params: list = []
        if username is not None:
            name = normalize_username(username) or ""
            conflict = self._query(
                "SELECT id FROM accounts WHERE lower(username) = ? AND id <> ?",
                (name, account_id),
            )
            if name and conflict:
                raise AccountError("Dieser Instagram-Username ist bereits einem anderen Account zugeordnet.")
            fields.append("username = ?")
            params.append(name)
            if display_name is None and name:
                fields.append("display_name = ?")
                params.append(name)
        if display_name is not None:
            fields.append("display_name = ?")
            params.append(str(display_name).strip())
        if not fields:
            return account
        params.append(account_id)
        with self._tx() as conn:
            conn.execute(f"UPDATE accounts SET {', '.join(fields)} WHERE id = ?", tuple(params))
        updated = self.get_account(account_id)
        if updated is None:
            raise AccountError("Der Account wurde nicht gefunden.")
        return updated

    def set_username_if_empty(self, account_id: str, username: str) -> bool:
        """Setzt den Namen nur, wenn der Account noch keinen hat (z. B. nach Login)."""
        name = normalize_username(username)
        if not name:
            return False
        account = self.get_account(account_id)
        if account is None or (account.get("username") or "").strip():
            return False
        if self.find_account_by_username(name):
            return False
        with self._tx() as conn:
            cursor = conn.execute(
                "UPDATE accounts SET username = ?, display_name = ? "
                "WHERE id = ? AND username = ''",
                (name, name, account_id),
            )
            return cursor.rowcount > 0

    def touch_account(self, account_id: str) -> None:
        with self._tx() as conn:
            conn.execute("UPDATE accounts SET last_opened_at = ? WHERE id = ?",
                         (now_iso(), account_id))

    def delete_account(self, account_id: str) -> bool:
        with self._tx() as conn:
            return conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,)).rowcount > 0

    # ------------------------------------------------------------------ Einstellungen
    def get_settings(self) -> dict:
        stored: dict = {}
        for row in self._query("SELECT key, value FROM settings"):
            try:
                stored[row["key"]] = json.loads(row["value"])
            except json.JSONDecodeError:
                continue
        result = {key: clamp_setting(key, stored.get(key, default))
                  for key, default in DEFAULT_SETTINGS.items()}
        if result["unfollow_delay_max"] < result["unfollow_delay_min"]:
            result["unfollow_delay_max"] = result["unfollow_delay_min"] + 5
        if result["scroll_delay_max"] < result["scroll_delay_min"]:
            result["scroll_delay_max"] = result["scroll_delay_min"] + 1
        return result

    def set_settings(self, values: dict) -> None:
        with self._tx() as conn:
            for key, value in values.items():
                if key not in DEFAULT_SETTINGS:
                    continue
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, json.dumps(clamp_setting(key, value))),
                )

    # ------------------------------------------------------------------ Ausnahmeliste
    def add_whitelist(self, username: str, note: str = "") -> bool:
        """Fügt einen (bereits normalisierten) Namen hinzu. True, wenn er neu war."""
        with self._tx() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO whitelist(username, note, added_at) VALUES(?, ?, ?)",
                (username, note, now_iso()),
            )
            return cursor.rowcount > 0

    def remove_whitelist(self, username: str) -> bool:
        with self._tx() as conn:
            return conn.execute(
                "DELETE FROM whitelist WHERE username = ?", (username,)
            ).rowcount > 0

    def list_whitelist(self) -> list[str]:
        return [r["username"] for r in self._query("SELECT username FROM whitelist ORDER BY username")]

    def is_whitelisted(self, username: str) -> bool:
        return bool(self._query("SELECT 1 FROM whitelist WHERE username = ?", (username,)))

    # ------------------------------------------------------------------ Follower / Following
    def replace_relationships(self, account_id: str, followers: list[str],
                              following: list[str], record_events: bool = True) -> dict:
        """Ersetzt beide Listen und schreibt Änderungen in den Verlauf.

        `record_events=False` ersetzt die Listen ohne Verlaufs-Ereignisse und markiert den
        Ausgangsstand als unsicher. Unvollständige Browser-Synchronisierungen rufen diese
        Funktion nicht mehr auf; sie behalten die zuletzt gespeicherten Listen.
        Gibt die Anzahl erkannter Änderungen zurück (Schlüssel siehe HISTORY_KINDS).
        """
        new_lists = {"followers": set(followers), "following": set(following)}
        summary = {kind: 0 for kind in HISTORY_KINDS}
        created_at, ts = now_iso(), time.time()
        with self._tx() as conn:
            old_lists = {
                list_type: {row["username"] for row in conn.execute(
                    "SELECT username FROM relationships WHERE account_id = ? AND list_type = ?",
                    (account_id, list_type))}
                for list_type in LIST_TYPES
            }
            events: list[tuple] = []
            for list_type in LIST_TYPES:
                baseline = conn.execute(
                    "SELECT value FROM meta WHERE key = ?",
                    (self._baseline_key(account_id, list_type),),
                ).fetchone()
                # Nur gegen einen bekannten, vollständigen Stand vergleichen.
                if not record_events or baseline is None or baseline["value"] != "1":
                    continue
                for direction, names in (
                        ("gained", new_lists[list_type] - old_lists[list_type]),
                        ("lost", old_lists[list_type] - new_lists[list_type])):
                    for username in sorted(names):
                        events.append((account_id, created_at, ts, list_type,
                                       direction, username))
                        summary[f"{list_type}_{direction}"] += 1
            if events:
                conn.executemany(
                    "INSERT INTO relationship_events(account_id, created_at, ts, list_type, "
                    "direction, username) VALUES(?,?,?,?,?,?)", events)
            conn.execute("DELETE FROM relationships WHERE account_id = ?", (account_id,))
            conn.executemany(
                "INSERT OR IGNORE INTO relationships(account_id, list_type, username) "
                "VALUES(?, 'followers', ?)",
                [(account_id, u) for u in new_lists["followers"]],
            )
            conn.executemany(
                "INSERT OR IGNORE INTO relationships(account_id, list_type, username) "
                "VALUES(?, 'following', ?)",
                [(account_id, u) for u in new_lists["following"]],
            )
            for list_type in LIST_TYPES:
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (self._baseline_key(account_id, list_type),
                     "1" if record_events else "0"),
                )
        return summary

    @staticmethod
    def _baseline_key(account_id: str, list_type: str) -> str:
        return f"relationships_baseline:{account_id}:{list_type}"

    def get_list(self, account_id: str, list_type: str) -> list[str]:
        if list_type not in LIST_TYPES:
            raise ValueError(list_type)
        return [r["username"] for r in self._query(
            "SELECT username FROM relationships WHERE account_id = ? AND list_type = ? "
            "ORDER BY username", (account_id, list_type))]

    def add_to_list(self, account_id: str, list_type: str, username: str) -> None:
        if list_type not in LIST_TYPES:
            raise ValueError(list_type)
        with self._tx() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO relationships(account_id, list_type, username) "
                "VALUES(?, ?, ?)",
                (account_id, list_type, username),
            )

    def remove_from_list(self, account_id: str, list_type: str, username: str) -> None:
        if list_type not in LIST_TYPES:
            raise ValueError(list_type)
        with self._tx() as conn:
            conn.execute(
                "DELETE FROM relationships WHERE account_id = ? AND list_type = ? AND username = ?",
                (account_id, list_type, username),
            )

    # ------------------------------------------------------------------ Verlauf
    def add_relationship_event(self, account_id: str, list_type: str, direction: str,
                               username: str, created_at: str | None = None,
                               ts: float | None = None) -> None:
        """Schreibt ein einzelnes Ereignis (z. B. eine sofort ausgeführte Entfolgung)."""
        if list_type not in LIST_TYPES:
            raise ValueError(list_type)
        if direction not in ("gained", "lost"):
            raise ValueError(direction)
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO relationship_events(account_id, created_at, ts, list_type, "
                "direction, username) VALUES(?,?,?,?,?,?)",
                (account_id, created_at or now_iso(), time.time() if ts is None else ts,
                 list_type, direction, username),
            )

    def list_relationship_events(self, account_id: str, kind: str | None = None,
                                 limit: int = 500) -> list[dict]:
        """Neueste Ereignisse des Accounts, optional gefiltert nach HISTORY_KINDS."""
        if kind is not None and kind not in HISTORY_KINDS:
            raise ValueError(kind)
        sql = "SELECT * FROM relationship_events WHERE account_id = ?"
        params: list = [account_id]
        if kind is not None:
            list_type, direction = HISTORY_KINDS[kind]
            sql += " AND list_type = ? AND direction = ?"
            params.extend([list_type, direction])
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        return [dict(row) for row in self._query(sql, tuple(params))]

    def count_relationship_events(self, account_id: str) -> int:
        rows = self._query(
            "SELECT COUNT(*) AS n FROM relationship_events WHERE account_id = ?",
            (account_id,),
        )
        return int(rows[0]["n"])

    # ------------------------------------------------------------------ Vergleichsergebnisse
    def replace_comparison(self, account_id: str, mutual: list[str],
                           not_following_back: list[str], fans: list[str]) -> None:
        with self._tx() as conn:
            conn.execute("DELETE FROM comparison_results WHERE account_id = ?", (account_id,))
            for category, names in (("mutual", mutual),
                                    ("not_following_back", not_following_back),
                                    ("fans", fans)):
                conn.executemany(
                    "INSERT OR IGNORE INTO comparison_results(account_id, category, username) "
                    "VALUES(?, ?, ?)",
                    [(account_id, category, u) for u in names],
                )

    def get_comparison_category(self, account_id: str, category: str) -> list[str]:
        if category not in CATEGORIES:
            raise ValueError(category)
        return [r["username"] for r in self._query(
            "SELECT username FROM comparison_results WHERE account_id = ? AND category = ? "
            "ORDER BY username", (account_id, category))]

    # ------------------------------------------------------------------ Synchronisierungen
    def add_sync(self, account_id: str, source: str, followers_count: int,
                 following_count: int, followers_expected: int | None,
                 following_expected: int | None, complete: bool, note: str = "",
                 created_at: str | None = None, ts: float | None = None) -> int:
        with self._tx() as conn:
            cursor = conn.execute(
                "INSERT INTO sync_history(account_id, created_at, ts, source, followers_count, "
                "following_count, followers_expected, following_expected, complete, note) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (account_id, created_at or now_iso(), time.time() if ts is None else ts,
                 source, followers_count, following_count, followers_expected,
                 following_expected, 1 if complete else 0, note),
            )
            return int(cursor.lastrowid)

    def last_sync(self, account_id: str) -> dict | None:
        rows = self._query(
            "SELECT * FROM sync_history WHERE account_id = ? ORDER BY id DESC LIMIT 1",
            (account_id,),
        )
        if not rows:
            return None
        data = dict(rows[0])
        data["complete"] = bool(data["complete"])
        return data

    def last_complete_sync(self, account_id: str) -> dict | None:
        """Letzter vollständiger Sync – auch wenn danach unvollständige Versuche kamen."""
        rows = self._query(
            "SELECT * FROM sync_history WHERE account_id = ? AND complete = 1 "
            "ORDER BY id DESC LIMIT 1",
            (account_id,),
        )
        if not rows:
            return None
        data = dict(rows[0])
        data["complete"] = True
        return data

    # ------------------------------------------------------------------ Aktionsprotokoll
    def log_action(self, account_id: str, action: str, username: str | None,
                   status: str, details: str = "", created_at: str | None = None,
                   ts: float | None = None) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO action_log(account_id, created_at, ts, action, username, status, details) "
                "VALUES(?,?,?,?,?,?,?)",
                (account_id, created_at or now_iso(), time.time() if ts is None else ts,
                 action, username, status, details),
            )

    def recent_actions(self, limit: int = 200, account_id: str | None = None) -> list[dict]:
        if account_id:
            rows = self._query(
                "SELECT * FROM action_log WHERE account_id = ? ORDER BY id DESC LIMIT ?",
                (account_id, int(limit)),
            )
        else:
            rows = self._query("SELECT * FROM action_log ORDER BY id DESC LIMIT ?", (int(limit),))
        return [dict(r) for r in rows]

    def all_actions(self, account_id: str | None = None) -> list[dict]:
        if account_id:
            rows = self._query(
                "SELECT * FROM action_log WHERE account_id = ? ORDER BY id", (account_id,))
        else:
            rows = self._query("SELECT * FROM action_log ORDER BY id")
        return [dict(r) for r in rows]

    def count_actions_since(self, account_id: str, action: str, status: str,
                            since_ts: float) -> int:
        rows = self._query(
            "SELECT COUNT(*) AS n FROM action_log "
            "WHERE account_id = ? AND action = ? AND status = ? AND ts >= ?",
            (account_id, action, status, since_ts),
        )
        return int(rows[0]["n"])

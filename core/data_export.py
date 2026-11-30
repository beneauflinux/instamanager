"""Export lokaler Daten als CSV bzw. JSON – pro Account."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from database.database import Database


def export_usernames_csv(path: str | Path, usernames: list[str]) -> int:
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["benutzername", "profil_url"])
        for name in usernames:
            writer.writerow([name, f"https://www.instagram.com/{name}/"])
    return len(usernames)


def export_actions_csv(path: str | Path, db: Database, account_id: str) -> int:
    rows = db.all_actions(account_id)
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["zeitpunkt", "aktion", "benutzername", "status", "details"])
        for row in rows:
            writer.writerow([row["created_at"], row["action"], row["username"] or "",
                             row["status"], row["details"] or ""])
    return len(rows)


def export_all_json(path: str | Path, db: Database, account_id: str) -> None:
    account = db.get_account(account_id) or {}
    payload = {
        "account": {"id": account.get("id"), "username": account.get("username")},
        "followers": db.get_list(account_id, "followers"),
        "following": db.get_list(account_id, "following"),
        "mutual": db.get_comparison_category(account_id, "mutual"),
        "not_following_back": db.get_comparison_category(account_id, "not_following_back"),
        "fans": db.get_comparison_category(account_id, "fans"),
        "whitelist": db.list_whitelist(),
        "last_sync": db.last_sync(account_id),
    }
    Path(path).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

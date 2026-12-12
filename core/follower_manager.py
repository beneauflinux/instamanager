"""Erfassung (Browser oder Export), Speicherung und Vergleich – immer pro Account."""
from __future__ import annotations

import logging
from pathlib import Path
from threading import Event
from typing import Callable

from core.comparison import compare
from core.errors import ConfigurationError
from core.export_parser import parse_export
from core.models import ComparisonResult, SyncSummary
from database.database import Database

log = logging.getLogger(__name__)

ProgressFn = Callable[[str, float | None], None]


class FollowerManager:
    def __init__(self, db: Database):
        self.db = db

    def _username(self, account_id: str) -> str:
        account = self.db.get_account(account_id)
        if account is None:
            raise ConfigurationError("Der ausgewählte Account wurde nicht gefunden.")
        username = (account.get("username") or "").strip()
        if not username:
            raise ConfigurationError(
                "Für diesen Account ist noch kein Instagram-Username gespeichert. "
                "Bitte öffne den Account und melde dich an oder benenne ihn um.")
        return username

    # ------------------------------------------------------------------ Erfassung per Browser
    def sync_from_browser(self, account_id: str, browser, stop_event: Event,
                          progress: ProgressFn) -> SyncSummary:
        """Liest Follower und Following im angemeldeten Browser aus.

        Bei einem Abbruch oder Fehler wird nichts gespeichert. Ein unvollständiger Lauf
        ersetzt keine gespeicherten Listen; er wird nur im Sync-Verlauf festgehalten.
        """
        own = self._username(account_id)
        settings = self.db.get_settings()
        delay = (settings["scroll_delay_min"], settings["scroll_delay_max"])

        progress("Prüfe Anmeldung …", None)
        browser.ensure_logged_in()
        browser.verify_own_profile(own)

        def phase(base: float):
            def report(message: str, fraction: float | None = None) -> None:
                progress(message, None if fraction is None else base + fraction * 0.5)
            return report

        followers = browser.collect_list(own, "followers", stop_event, phase(0.0), delay)
        following = browser.collect_list(own, "following", stop_event, phase(0.5), delay)

        follower_names = [u for u in followers.usernames if u != own]
        following_names = [u for u in following.usernames if u != own]
        complete = followers.complete and following.complete

        # Unvollständige Läufe dürfen die zuletzt gespeicherten Listen nicht ersetzen.
        # Sonst würde zum Beispiel eine nicht geladene Followerliste gute Daten löschen.
        # Der Versuch wird nur im Sync-Verlauf protokolliert; Listen und Vergleich bleiben
        # unverändert.
        if complete:
            self.db.replace_relationships(account_id, follower_names, following_names)
            note = ""
        else:
            last_complete = self.db.last_complete_sync(account_id)
            if last_complete is not None:
                kept = ("Die zuletzt gespeicherten Follower- und Following-Listen bleiben "
                        "unverändert (letzter vollständiger Sync: "
                        f"{last_complete['created_at'].replace('T', ' ')}). ")
            else:
                kept = ("Es gibt noch keinen vollständigen Sync; vorhandene Listen bleiben "
                        "unverändert. ")
            note = ("Die Listen konnten nicht vollständig geladen werden. " + kept +
                    "Entfolgen ist gesperrt. Bitte erneut synchronisieren oder den "
                    "Instagram-Export importieren.")
        self.db.add_sync(account_id, "browser", len(follower_names), len(following_names),
                         followers.expected, following.expected, complete, note)
        if complete:
            self.recompute(account_id)
        log.info("Browser-Sync für Account %s: %d Follower, %d Following, vollständig=%s",
                 account_id, len(follower_names), len(following_names), complete)
        return SyncSummary("browser", len(follower_names), len(following_names),
                           followers.expected, following.expected, complete, note)

    # ------------------------------------------------------------------ Import des offiziellen Exports
    def import_from_export(self, account_id: str, path: str | Path) -> SyncSummary:
        data = parse_export(path)
        self.db.replace_relationships(account_id, data.followers, data.following)
        note = "Quelle: offizieller Instagram-Export (Daten können veraltet sein)."
        self.db.add_sync(account_id, "export", len(data.followers), len(data.following),
                         len(data.followers), len(data.following), True, note)
        self.recompute(account_id)
        log.info("Export für Account %s importiert: %d Follower, %d Following",
                 account_id, len(data.followers), len(data.following))
        return SyncSummary("export", len(data.followers), len(data.following),
                           len(data.followers), len(data.following), True, note)

    # ------------------------------------------------------------------ Vergleich
    def recompute(self, account_id: str) -> ComparisonResult:
        result = compare(self.db.get_list(account_id, "followers"),
                         self.db.get_list(account_id, "following"))
        self.db.replace_comparison(account_id, result.mutual,
                                   result.not_following_back, result.fans)
        return result

    def get_comparison(self, account_id: str) -> ComparisonResult:
        return ComparisonResult(
            mutual=self.db.get_comparison_category(account_id, "mutual"),
            not_following_back=self.db.get_comparison_category(account_id, "not_following_back"),
            fans=self.db.get_comparison_category(account_id, "fans"),
        )

    def get_stats(self, account_id: str) -> dict:
        comparison = self.get_comparison(account_id)
        return {
            "followers": len(self.db.get_list(account_id, "followers")),
            "following": len(self.db.get_list(account_id, "following")),
            "mutual": len(comparison.mutual),
            "non_followers": len(comparison.not_following_back),
            "fans": len(comparison.fans),
            "protected": len(self.db.list_whitelist()),
            "last_sync": self.db.last_sync(account_id),
            "last_complete_sync": self.db.last_complete_sync(account_id),
        }

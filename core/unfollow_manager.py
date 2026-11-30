"""Sichere Aktionsverwaltung für das Entfolgen – pro Account.

Sicherheitsprinzipien:
  * Nur mit vollständigen, vorhandenen Daten (sonst würden Follower fälschlich als Nicht-Follower gelten).
  * Ausnahmeliste wird beim Planen UND unmittelbar vor jeder einzelnen Aktion erneut geprüft.
  * Sitzungs- und Tageslimits sowie zufällige Pausen (harte Obergrenzen in core.config).
  * Sofortiger Stopp bei Warnungen, Sicherheitsprüfungen, Abmeldung, Browser-/Verbindungsproblemen,
    mehreren Fehlern in Folge oder auf Knopfdruck.
  * Jede Aktion wird im Aktionsprotokoll festgehalten.
"""
from __future__ import annotations

import logging
import random
import time
from threading import Event
from typing import Callable

from core.errors import (AppError, BrowserClosedError, ConnectionLostError, IncompleteDataError,
                         LimitReachedError, NotLoggedInError, OperationCancelled, PageLoadError,
                         SecurityCheckError)
from core.follower_manager import FollowerManager
from core.models import UnfollowOutcome, UnfollowPlan, UnfollowReport
from core.utils import normalize_username
from core.whitelist_manager import WhitelistManager
from database.database import Database

log = logging.getLogger(__name__)

ProgressFn = Callable[[str, float | None], None]
PauseFn = Callable[[float, Event], None]

LIGHT_PAUSE = (4.0, 9.0)  # kurze Pause nach Aktionen, bei denen nichts verändert wurde


def _default_pause(seconds: float, stop_event: Event) -> None:
    stop_event.wait(seconds)


class UnfollowManager:
    def __init__(self, db: Database, whitelist: WhitelistManager,
                 follower_manager: FollowerManager, pause: PauseFn | None = None):
        self.db = db
        self.whitelist = whitelist
        self.follower_manager = follower_manager
        self._pause = pause or _default_pause

    # ------------------------------------------------------------------ Planung
    def remaining_quota(self, account_id: str, settings: dict | None = None) -> int:
        """Wie viele Entfolgen-Aktionen sind jetzt noch erlaubt (Sitzungs- und Tageslimit)?"""
        settings = settings or self.db.get_settings()
        used_today = self.db.count_actions_since(
            account_id, "unfollow", UnfollowOutcome.UNFOLLOWED.value,
            time.time() - 24 * 3600)
        remaining_day = max(0, settings["max_unfollows_per_day"] - used_today)
        return min(settings["max_unfollows_per_session"], remaining_day)

    def build_plan(self, account_id: str, selected: list[str] | None = None) -> UnfollowPlan:
        """Ermittelt die Kandidaten. `selected=None` bedeutet: alle Nicht-Follower."""
        sync = self.db.last_sync(account_id)
        if sync is None:
            raise IncompleteDataError(
                "Es liegen noch keine Daten vor. Bitte zuerst synchronisieren oder einen "
                "Instagram-Export importieren.")
        if not sync["complete"]:
            raise IncompleteDataError(
                "Die letzte Synchronisierung war unvollständig. Aus Sicherheitsgründen wird "
                "nichts entfolgt, solange die Listen nicht vollständig vorliegen.")

        known = self.db.get_comparison_category(account_id, "not_following_back")
        known_set = set(known)
        if selected is None:
            wanted = list(known)
        else:
            wanted = []
            for raw in selected:
                name = normalize_username(raw)
                # Nur Accounts, die laut Daten wirklich Nicht-Follower sind, kommen infrage.
                if name and name in known_set and name not in wanted:
                    wanted.append(name)

        protected_set = self.whitelist.snapshot()
        candidates = [u for u in wanted if u not in protected_set]
        protected = [u for u in wanted if u in protected_set]
        return UnfollowPlan(candidates, protected, self.remaining_quota(account_id),
                            sync["source"], sync["created_at"])

    # ------------------------------------------------------------------ Ausführung
    def execute(self, account_id: str, plan: UnfollowPlan, browser, stop_event: Event,
                progress: ProgressFn) -> UnfollowReport:
        settings = self.db.get_settings()
        quota = self.remaining_quota(account_id, settings)
        if quota <= 0:
            raise LimitReachedError(
                "Das Tageslimit für Entfolgen-Aktionen ist erreicht. Bitte versuche es später erneut.")

        pending = list(plan.candidates)
        report = UnfollowReport()
        successes = 0
        consecutive_errors = 0
        max_errors = settings["max_consecutive_errors"]
        delay = (settings["unfollow_delay_min"], settings["unfollow_delay_max"])
        index = 0

        try:
            browser.ensure_logged_in()
            for index, username in enumerate(pending):
                if stop_event.is_set():
                    report.stopped_reason = "Vom Benutzer gestoppt."
                    break
                if successes >= quota:
                    report.stopped_reason = (
                        f"Sicherheitslimit erreicht ({quota} Entfolgen-Aktionen). "
                        "Die übrigen Accounts bleiben für später offen.")
                    break

                # Ausnahmeliste unmittelbar vor der Aktion erneut prüfen.
                if self.whitelist.is_protected(username):
                    self._record(account_id, username, UnfollowOutcome.WHITELISTED, "Ausnahmeliste")
                    report.add(UnfollowOutcome.WHITELISTED)
                    continue

                progress(f"Entfolge @{username} ({successes + 1}/{min(quota, len(pending))}) …",
                         index / max(1, len(pending)))
                try:
                    outcome = browser.unfollow(username)
                    details = ""
                except SecurityCheckError as exc:
                    self._record(account_id, username, UnfollowOutcome.BLOCKED, exc.message)
                    report.add(UnfollowOutcome.BLOCKED)
                    report.stopped_reason = exc.message
                    break
                except (NotLoggedInError, BrowserClosedError, ConnectionLostError) as exc:
                    self._record(account_id, username, UnfollowOutcome.ERROR, exc.message)
                    report.stopped_reason = exc.message
                    break
                except OperationCancelled:
                    report.stopped_reason = "Vom Benutzer gestoppt."
                    break
                except (PageLoadError, AppError) as exc:
                    outcome, details = UnfollowOutcome.ERROR, exc.message
                except Exception as exc:  # unerwarteter Fehler: aus Sicherheitsgründen anhalten
                    log.exception("Unerwarteter Fehler beim Entfolgen von %s", username)
                    self._record(account_id, username, UnfollowOutcome.ERROR, f"Unerwartet: {exc}")
                    report.add(UnfollowOutcome.ERROR)
                    report.stopped_reason = f"Unerwarteter Fehler: {exc}"
                    break

                self._record(account_id, username, outcome, details)
                report.add(outcome)
                self._apply_side_effects(account_id, username, outcome)

                if outcome in (UnfollowOutcome.ERROR, UnfollowOutcome.UNKNOWN_STATE):
                    consecutive_errors += 1
                    if consecutive_errors >= max_errors:
                        report.stopped_reason = (
                            f"{consecutive_errors} Fehler bzw. unklare Zustände in Folge – "
                            "zur Sicherheit angehalten.")
                        break
                else:
                    consecutive_errors = 0
                if outcome == UnfollowOutcome.UNFOLLOWED:
                    successes += 1

                is_last = index >= len(pending) - 1
                if not is_last and successes < quota:
                    low, high = LIGHT_PAUSE if outcome in (
                        UnfollowOutcome.ALREADY_NOT_FOLLOWING, UnfollowOutcome.NOT_FOUND,
                        UnfollowOutcome.FOLLOWS_BACK) else delay
                    wait = random.uniform(low, high)
                    progress(f"Pause von {wait:.0f} s …", index / max(1, len(pending)))
                    self._pause(wait, stop_event)
        except (NotLoggedInError, BrowserClosedError, ConnectionLostError, SecurityCheckError) as exc:
            report.stopped_reason = exc.message
        finally:
            report.remaining = max(0, len(pending) - report.handled)
            self.follower_manager.recompute(account_id)
        return report

    # ------------------------------------------------------------------ intern
    def _record(self, account_id: str, username: str, outcome: UnfollowOutcome,
                details: str = "") -> None:
        self.db.log_action(account_id, "unfollow", username, outcome.value, details)

    def _apply_side_effects(self, account_id: str, username: str,
                            outcome: UnfollowOutcome) -> None:
        """Hält die lokalen Daten nach einer Aktion aktuell."""
        if outcome == UnfollowOutcome.UNFOLLOWED:
            self.db.remove_from_list(account_id, "following", username)
            # Sofort im Verlauf sichtbar, noch bevor die nächste Synchronisierung läuft.
            self.db.add_relationship_event(account_id, "following", "lost", username)
        elif outcome in (UnfollowOutcome.ALREADY_NOT_FOLLOWING, UnfollowOutcome.NOT_FOUND):
            self.db.remove_from_list(account_id, "following", username)
        elif outcome == UnfollowOutcome.FOLLOWS_BACK:
            # Der Account folgt doch zurück – die gespeicherten Daten waren veraltet.
            self.db.add_to_list(account_id, "followers", username)

"""Worker-Thread für alle Playwright-Browser.

Die GUI (Tkinter-Hauptthread) reicht Aufgaben per `submit(account_id, …)` ein. Der Worker
verwaltet pro Account ein eigenes persistentes Chromium-Fenster und führt Aufgaben
nacheinander im eigenen Thread aus. Im Leerlauf prüft er Anmeldestatus und versucht bei
neuen Accounts den Username zu erkennen.
"""
from __future__ import annotations

import logging
import queue
import threading
from pathlib import Path
from typing import Callable

from browser.instagram_browser import InstagramBrowser
from core import legacy_migration
from core.accounts import safe_account_id
from core.errors import AppError, ConfigurationError, OperationCancelled
from core.models import BatchSyncResult

try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:  # pragma: no cover
    PLAYWRIGHT_AVAILABLE = False

log = logging.getLogger(__name__)

_SHUTDOWN = object()
_IDLE_CHECK_SECONDS = 3.0
_CLOSE = "close"
_TASK = "task"
_BATCH = "batch"


class BrowserWorker(threading.Thread):
    def __init__(self, db, profiles_dir: str | Path, post: Callable[..., None],
                 on_status: Callable[[dict], None],
                 on_username: Callable[[str, str], None]):
        """
        post(callable, *args)         – führt callable im GUI-Thread aus
        on_status({account_id: …})    – wird im GUI-Thread mit den Session-Status aufgerufen
        on_username(account_id, name) – im GUI-Thread, wenn ein Username erkannt wurde
        """
        super().__init__(name="BrowserWorker", daemon=True)
        self.db = db
        self.profiles_dir = Path(profiles_dir)
        self.stop_event = threading.Event()
        self._tasks: queue.Queue = queue.Queue()
        self._post = post
        self._on_status = on_status
        self._on_username = on_username
        self._browsers: dict[str, InstagramBrowser] = {}
        self._pw = None
        self._last_status: dict[str, str] = {}

    # ------------------------------------------------------------------ API für die GUI
    def submit(self, account_id: str, func: Callable,
               on_success: Callable | None = None,
               on_error: Callable | None = None) -> None:
        """func(browser, stop_event) läuft im Worker-Thread."""
        self._tasks.put((_TASK, account_id, func, on_success, on_error))

    def close_account(self, account_id: str) -> None:
        """Schließt das Browserfenster eines Accounts (das Profil bleibt erhalten)."""
        self._tasks.put((_CLOSE, account_id, None, None, None))

    def request_stop(self) -> None:
        """Notfall-Stopp: laufende Vorgänge brechen beim nächsten Schritt ab."""
        self.stop_event.set()

    def shutdown(self) -> None:
        self.stop_event.set()
        self._tasks.put(_SHUTDOWN)
        self.join(timeout=10)

    # ------------------------------------------------------------------ Thread-Schleife
    def run(self) -> None:
        try:
            while True:
                try:
                    item = self._tasks.get(timeout=_IDLE_CHECK_SECONDS)
                except queue.Empty:
                    self._idle()
                    continue
                if item is _SHUTDOWN:
                    break
                if item[0] == _BATCH:
                    _, account_ids, batch_func, on_progress, on_done = item
                    self.stop_event.clear()
                    try:
                        results = self._run_batch(account_ids, batch_func, on_progress)
                    except BaseException as exc:  # noqa: BLE001 - GUI immer informieren
                        log.exception("Batch-Synchronisierung fehlgeschlagen")
                        results = []
                    if on_done:
                        self._post(on_done, results)
                    self._publish_status()
                    continue
                kind, account_id, func, on_success, on_error = item
                if kind == _CLOSE:
                    self._close_browser(account_id)
                    self._publish_status()
                    continue
                self.stop_event.clear()
                try:
                    browser = self._ensure_browser(account_id)
                    result = func(browser, self.stop_event)
                except BaseException as exc:  # noqa: BLE001 - alles an die GUI melden
                    log.info("Aufgabe fehlgeschlagen: %r", exc)
                    if on_error:
                        self._post(on_error, exc)
                else:
                    if on_success:
                        self._post(on_success, result)
                finally:
                    self._publish_status()
        finally:
            self._close_all()

    # ------------------------------------------------------------------ Batch
    def submit_batch(self, account_ids: list[str], func: Callable,
                     on_progress: Callable | None = None,
                     on_done: Callable | None = None) -> None:
        """Synchronisiert mehrere bereits geöffnete Accounts nacheinander.

        func(browser, account_id, stop_event, progress) läuft pro Account. Fehler und
        fehlende Anmeldungen werden je Account gesammelt, aber nie weitergereicht – die
        übrigen Accounts laufen weiter. `on_done` erhält eine Liste von BatchSyncResult.
        """
        self._tasks.put((_BATCH, list(account_ids), func, on_progress, on_done))

    def _run_batch(self, account_ids: list[str], func: Callable,
                   on_progress: Callable | None) -> list[BatchSyncResult]:
        """Führt func für jeden bereits geöffneten Account aus (nur Worker-Thread)."""
        total = len(account_ids)
        results: list[BatchSyncResult] = []
        cancelled = False
        for position, account_id in enumerate(account_ids, start=1):
            account = self.db.get_account(account_id)
            username = (account.get("username") or "") if account else ""
            if account is None:
                results.append(BatchSyncResult(account_id, username, "skipped",
                                               "Account nicht gefunden"))
                continue
            if cancelled or self.stop_event.is_set():
                cancelled = True
                results.append(BatchSyncResult(account_id, username, "cancelled",
                                               "Vom Benutzer gestoppt."))
                continue
            browser = self._browsers.get(account_id)
            if browser is None or not browser.is_open():
                results.append(BatchSyncResult(account_id, username, "skipped",
                                               "Browser nicht mehr geöffnet"))
                continue
            if browser.session_status() != "logged_in":
                results.append(BatchSyncResult(account_id, username, "skipped",
                                               "Nicht angemeldet"))
                continue

            def progress(message: str, fraction: float | None = None,
                         position=position, total=total,
                         account_id=account_id) -> None:
                if on_progress:
                    self._post(on_progress, position, total, account_id, message, fraction)

            if on_progress:
                self._post(on_progress, position, total, account_id, "Starte …", None)
            try:
                summary = func(browser, account_id, self.stop_event, progress)
            except OperationCancelled:
                cancelled = True
                results.append(BatchSyncResult(account_id, username, "cancelled",
                                               "Vom Benutzer gestoppt."))
            except AppError as exc:
                results.append(BatchSyncResult(account_id, username, "error", exc.message))
            except Exception as exc:  # noqa: BLE001 - ein Account darf die anderen nicht stoppen
                log.exception("Batch-Sync für Account %s fehlgeschlagen", account_id)
                results.append(BatchSyncResult(account_id, username, "error",
                                               f"Unerwartet: {exc}"))
            else:
                results.append(BatchSyncResult(account_id, username, "ok", "", summary))
            if self.stop_event.is_set() and not cancelled:
                cancelled = True  # Stopp nach einem erfolgreichen Account
        return results

    # ------------------------------------------------------------------ Browser-Verwaltung
    def _ensure_browser(self, account_id: str) -> InstagramBrowser:
        existing = self._browsers.get(account_id)
        if existing is not None:
            if existing.is_open():
                existing.bring_to_front()
                return existing
            existing.close()
            self._browsers.pop(account_id, None)

        account = self.db.get_account(account_id)
        if account is None:
            raise AppError("Der ausgewählte Account wurde nicht gefunden.")
        if not PLAYWRIGHT_AVAILABLE:
            raise ConfigurationError(
                "Playwright ist nicht installiert. Bitte ausführen: pip install -r requirements.txt")
        if self._pw is None:
            self._pw = sync_playwright().start()

        settings = self.db.get_settings()
        browser = InstagramBrowser(
            account_id,
            self.profiles_dir / safe_account_id(account_id),
            locale=settings["browser_locale"],
            pw=self._pw,
        )
        browser.start()
        try:
            legacy_migration.inject_session_cookies(self.db, account_id, browser.context)
        except Exception:
            # Die Übernahme ist nur eine Komfortfunktion; bei einem Fehler kann der
            # Benutzer sich weiterhin manuell im Browser anmelden.
            log.exception("Alte Browser-Session für Account %s konnte nicht übernommen werden.",
                          account_id)
        try:
            browser.open_home()
        except Exception:
            browser.close()
            raise
        self._browsers[account_id] = browser
        self.db.touch_account(account_id)
        log.info("Browser für Account %s geöffnet.", account_id)
        return browser

    def _close_browser(self, account_id: str) -> None:
        browser = self._browsers.pop(account_id, None)
        if browser is not None:
            browser.close()
            log.info("Browser für Account %s geschlossen.", account_id)

    def _close_all(self) -> None:
        for account_id in list(self._browsers):
            self._close_browser(account_id)
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None

    # ------------------------------------------------------------------ Leerlauf
    def _idle(self) -> None:
        for account_id, browser in list(self._browsers.items()):
            try:
                if not browser.is_open():
                    browser.close()
                    self._browsers.pop(account_id, None)
                    continue
                if browser.session_status() != "logged_in":
                    continue
                account = self.db.get_account(account_id)
                if account is not None and not (account.get("username") or "").strip():
                    name = browser.detect_username()
                    if name and self.db.set_username_if_empty(account_id, name):
                        log.info("Username für Account %s erkannt.", account_id)
                        self._post(self._on_username, account_id, name)
            except Exception:
                log.debug("Leerlauf-Prüfung für Account %s fehlgeschlagen", account_id,
                          exc_info=True)
        self._publish_status()

    def _publish_status(self) -> None:
        statuses: dict[str, str] = {}
        for account_id, browser in list(self._browsers.items()):
            try:
                statuses[account_id] = browser.session_status()
            except Exception:
                statuses[account_id] = "closed"
        if statuses != self._last_status:
            self._last_status = statuses.copy()
            self._post(self._on_status, statuses)

"""Hauptfenster: Account-Sidebar, Navigation, Dienste und Aufgabenverwaltung."""
from __future__ import annotations

import logging
import queue
from tkinter import messagebox

import customtkinter as ctk

from browser.worker import BrowserWorker
from core.accounts import AccountManager, account_label
from core.config import APP_NAME, PROFILES_DIR
from core.errors import (AccountError, AppError, BrowserClosedError, NotLoggedInError,
                         OperationCancelled, SecurityCheckError)
from core.follower_manager import FollowerManager
from core.legacy_migration import migrate_legacy_data
from core.models import BatchSyncReport, BatchSyncResult, UnfollowOutcome, UnfollowReport
from core.unfollow_manager import UnfollowManager
from core.whitelist_manager import WhitelistManager
from database.database import Database
from gui.accounts import AccountsPanel
from gui.dashboard import DashboardView
from gui.diagnostics import DiagnosticsView
from gui.dialogs import ExportSourceDialog, UnfollowPreviewDialog
from gui.followers import FollowersView, FollowingView, NonFollowersView
from gui.history import HistoryView
from gui.settings import SettingsView
from gui.theme import COLORS, apply_treeview_style, font
from gui.whitelist import WhitelistView

log = logging.getLogger(__name__)

NAV_ITEMS = [
    ("dashboard", "▦  Dashboard"),
    ("non_followers", "⚠  Nicht-Follower"),
    ("followers", "♥  Follower"),
    ("following", "➜  Following"),
    ("history", "↺  Verlauf"),
    ("whitelist", "🛡  Ausnahmen"),
    ("settings", "⚙  Einstellungen"),
    ("diagnostics", "🩺  Diagnose"),
]


class App(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1280x840")
        self.minsize(1090, 720)
        self.configure(fg_color=COLORS["bg"])
        apply_treeview_style()

        # Dienste
        self.db = Database()
        try:
            migrate_legacy_data(self.db)
        except Exception:  # noqa: BLE001 - Import darf den Start nicht verhindern
            log.exception("Import der alten Programme fehlgeschlagen")
        self.account_manager = AccountManager(self.db)
        self.whitelist = WhitelistManager(self.db)
        self.follower_manager = FollowerManager(self.db)
        self.unfollow_manager = UnfollowManager(self.db, self.whitelist, self.follower_manager)

        # Zustand
        self.selected_id: str | None = None
        self.connections: dict[str, str] = {}
        self.busy = False
        self._active_account_id: str | None = None
        self._indeterminate = False
        self._ui_queue: queue.Queue = queue.Queue()
        self.worker = BrowserWorker(
            self.db, PROFILES_DIR,
            post=self.post,
            on_status=self._on_status,
            on_username=self._on_username,
        )
        self.worker.start()

        self._build_layout()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._drain_ui_queue)

        accounts = self.account_manager.list()
        self.selected_id = accounts[0]["id"] if accounts else None
        self.refresh_accounts()
        self.show_view("dashboard")
        self.refresh_data()
        self.refresh_state()

    # ------------------------------------------------------------------ Aufbau
    def _build_layout(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        sidebar = ctk.CTkFrame(self, width=280, fg_color=COLORS["sidebar"], corner_radius=0)
        sidebar.grid(row=0, column=0, rowspan=2, sticky="nsew")
        sidebar.grid_propagate(False)
        inner = ctk.CTkFrame(sidebar, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=14, pady=(18, 12))

        ctk.CTkLabel(inner, text="INSTA\nMANAGER", font=font(20, True), justify="left").pack(
            anchor="w", padx=4, pady=(0, 14))
        self.accounts_panel = AccountsPanel(inner, self)
        self.accounts_panel.pack(fill="x")

        ctk.CTkFrame(inner, height=1, fg_color=COLORS["border"]).pack(fill="x", pady=10)
        ctk.CTkLabel(inner, text="MENÜ", font=font(11, True),
                     text_color=COLORS["muted"]).pack(anchor="w", padx=4, pady=(0, 4))

        self.nav_buttons: dict[str, ctk.CTkButton] = {}
        for key, label in NAV_ITEMS:
            button = ctk.CTkButton(
                inner, text=label, anchor="w", height=32, corner_radius=9,
                fg_color="transparent", hover_color=COLORS["card_hover"],
                text_color=COLORS["text"], font=font(13),
                command=lambda name=key: self.show_view(name))
            button.pack(fill="x")
            self.nav_buttons[key] = button

        ctk.CTkLabel(
            inner, text="Daten bleiben lokal.\nKeine Passwörter gespeichert.",
            font=font(10), text_color=COLORS["muted"], justify="left",
        ).pack(side="bottom", anchor="w", padx=4, pady=(8, 0))

        content = ctk.CTkFrame(self, fg_color="transparent")
        content.grid(row=0, column=1, sticky="nsew", padx=26, pady=(22, 8))
        content.grid_columnconfigure(0, weight=1)
        content.grid_rowconfigure(0, weight=1)
        self.views = {
            "dashboard": DashboardView(content, self),
            "non_followers": NonFollowersView(content, self),
            "followers": FollowersView(content, self),
            "following": FollowingView(content, self),
            "history": HistoryView(content, self),
            "whitelist": WhitelistView(content, self),
            "settings": SettingsView(content, self),
            "diagnostics": DiagnosticsView(content, self),
        }
        for view in self.views.values():
            view.grid(row=0, column=0, sticky="nsew")

        footer = ctk.CTkFrame(self, fg_color=COLORS["sidebar"], corner_radius=0, height=54)
        footer.grid(row=1, column=1, sticky="ew")
        footer.grid_columnconfigure(1, weight=1)
        self.status_label = ctk.CTkLabel(footer, text="Bereit.", text_color=COLORS["muted"],
                                         anchor="w")
        self.status_label.grid(row=0, column=0, sticky="w", padx=(26, 14), pady=14)
        self.progress = ctk.CTkProgressBar(footer, mode="determinate", height=8)
        self.progress.set(0)
        self.progress.grid(row=0, column=1, sticky="ew", padx=10)
        self.stop_button = ctk.CTkButton(
            footer, text="⛔ Stopp", width=100, state="disabled",
            fg_color=COLORS["danger"], hover_color=COLORS["danger_hover"],
            command=self.stop_current)
        self.stop_button.grid(row=0, column=2, padx=(10, 26))

    def show_view(self, key: str) -> None:
        view = self.views[key]
        view.tkraise()
        for name, button in self.nav_buttons.items():
            button.configure(fg_color=COLORS["accent"] if name == key else "transparent")
        view.on_show()

    # ------------------------------------------------------------------ Account-Zustand
    @property
    def account(self) -> dict | None:
        return self.db.get_account(self.selected_id)

    @property
    def account_id(self) -> str | None:
        return self.selected_id

    @property
    def connection(self) -> str:
        if not self.selected_id:
            return "closed"
        return self.connections.get(self.selected_id, "closed")

    def refresh_accounts(self) -> None:
        accounts = self.account_manager.list()
        if self.selected_id is None or not any(a["id"] == self.selected_id for a in accounts):
            self.selected_id = accounts[0]["id"] if accounts else None
        self.accounts_panel.refresh()

    def select_account(self, account_id: str) -> None:
        if not any(a["id"] == account_id for a in self.account_manager.list()):
            return
        self.selected_id = account_id
        self.accounts_panel.refresh()
        self.refresh_data()
        self.refresh_state()
        self.set_status(f"Account {account_label(self.account)} ausgewählt.")

    def add_account(self) -> None:
        if self.busy:
            return
        try:
            account = self.account_manager.add()
        except AppError as exc:
            messagebox.showerror("Account", exc.message)
            return
        self.selected_id = account["id"]
        self.refresh_accounts()
        self.refresh_data()
        self.refresh_state()
        self.set_status("Account angelegt. Bitte im Browser anmelden.")
        self.open_account()

    def rename_account(self, username: str) -> None:
        account = self.account
        if account is None:
            return
        try:
            self.account_manager.rename(account["id"], username)
        except AppError as exc:
            messagebox.showerror("Umbenennen", exc.message)
            return
        self.refresh_accounts()
        self.refresh_data()
        self.refresh_state()
        self.set_status(f"Account umbenannt in @{username}.")

    def delete_account(self) -> None:
        account = self.account
        if account is None:
            return
        answer = messagebox.askyesno(
            "Account entfernen",
            f"„{account_label(account)}“ aus der Liste entfernen?\n\n"
            "Die gespeicherten Follower-Daten dieses Accounts werden gelöscht. "
            "Der Browser-Speicher bleibt erhalten, damit die Sitzung nicht verloren geht.",
        )
        if not answer:
            return
        self.worker.close_account(account["id"])
        self.db.delete_account(account["id"])
        self.connections.pop(account["id"], None)
        self.selected_id = None
        self.refresh_accounts()
        self.refresh_data()
        self.refresh_state()
        self.set_status("Account entfernt. Der Browser-Speicher bleibt auf der Festplatte.")

    # ------------------------------------------------------------------ UI-Queue
    def post(self, func, *args) -> None:
        """Thread-sicher: führt func(*args) im GUI-Thread aus."""
        self._ui_queue.put(lambda: func(*args))

    def _drain_ui_queue(self) -> None:
        try:
            while True:
                callback = self._ui_queue.get_nowait()
                try:
                    callback()
                except Exception:
                    log.exception("Fehler in GUI-Callback")
        except queue.Empty:
            pass
        self.after(100, self._drain_ui_queue)

    # ------------------------------------------------------------------ Aktualisierung
    def refresh_data(self) -> None:
        for view in self.views.values():
            view.refresh_data()

    def refresh_state(self) -> None:
        self.accounts_panel.refresh()
        for view in self.views.values():
            view.refresh_state()

    def set_status(self, message: str) -> None:
        self.status_label.configure(text=message)

    def set_progress(self, message: str, fraction: float | None = None) -> None:
        self.status_label.configure(text=message)
        if fraction is None:
            if not self._indeterminate:
                self.progress.configure(mode="indeterminate")
                self.progress.start()
                self._indeterminate = True
        else:
            if self._indeterminate:
                self.progress.stop()
                self.progress.configure(mode="determinate")
                self._indeterminate = False
            self.progress.set(max(0.0, min(1.0, fraction)))

    def _set_busy(self, busy: bool, title: str = "") -> None:
        self.busy = busy
        self.stop_button.configure(state="normal" if busy else "disabled")
        if busy:
            self.set_progress(title, None)
        else:
            if self._indeterminate:
                self.progress.stop()
                self.progress.configure(mode="determinate")
                self._indeterminate = False
            self.progress.set(0)
        self.refresh_state()

    def stop_current(self) -> None:
        self.worker.request_stop()
        self.set_status("Stoppe … (der aktuelle Schritt wird noch abgeschlossen)")

    # ------------------------------------------------------------------ Browser-Aufgaben
    def run_account_task(self, title: str, func, on_success=None, on_error=None) -> bool:
        """Führt func(browser, stop_event, progress) für den ausgewählten Account aus."""
        if self.busy:
            messagebox.showinfo("Bitte warten", "Es läuft bereits ein Vorgang.")
            return False
        account = self.account
        if account is None:
            messagebox.showinfo("Kein Account", "Bitte lege zuerst einen Account an.")
            return False
        self._active_account_id = account["id"]
        self._set_busy(True, title)

        def progress(message: str, fraction: float | None = None) -> None:
            self.post(self.set_progress, message, fraction)

        def job(browser, stop_event):
            return func(browser, stop_event, progress)

        def done(result) -> None:
            self._set_busy(False)
            self.set_status("Fertig.")
            self._active_account_id = None
            if on_success:
                on_success(result)

        def failed(exc: BaseException) -> None:
            self._set_busy(False)
            self._handle_error(exc)
            self._active_account_id = None
            if on_error:
                on_error(exc)

        self.worker.submit(account["id"], job, done, failed)
        return True

    def run_ui_self_test(self, on_result) -> bool:
        """Testet die Instagram-Oberfläche des ausgewählten Accounts (nur lesend).

        on_result(checks, None) bei Erfolg, on_result(None, fehler) bei Abbruch.
        """
        if self.busy:
            on_result(None, RuntimeError("Es läuft bereits ein Vorgang."))
            return False
        account = self.account
        if account is None:
            on_result(None, RuntimeError("Bitte wähle zuerst einen Account aus."))
            return False
        username = (account.get("username") or "").strip()
        if not username:
            on_result(None, RuntimeError(
                "Für diesen Account ist noch kein Instagram-Username gespeichert. "
                "Bitte öffne ihn und melde dich an oder benenne ihn um."))
            return False
        self._set_busy(True, f"Teste Instagram-Oberfläche für @{username} …")

        def job(browser, _stop_event):
            return browser.run_ui_self_test(username)

        def done(result) -> None:
            self._set_busy(False)
            on_result(result, None)

        def failed(exc) -> None:
            self._set_busy(False)
            on_result(None, exc)

        self.worker.submit(account["id"], job, done, failed)
        return True

    def _handle_error(self, exc: BaseException) -> None:
        if isinstance(exc, OperationCancelled):
            self.set_status("Vorgang abgebrochen.")
            self.refresh_state()
            return
        account_id = self._active_account_id or self.selected_id
        if account_id:
            if isinstance(exc, NotLoggedInError):
                self.connections[account_id] = "logged_out"
            elif isinstance(exc, BrowserClosedError):
                self.connections[account_id] = "closed"
        self.refresh_state()
        if isinstance(exc, AppError):
            self.set_status(exc.message)
            show = messagebox.showwarning if isinstance(exc, SecurityCheckError) else messagebox.showerror
            show("Hinweis" if isinstance(exc, SecurityCheckError) else "Fehler", exc.message)
        else:
            log.error("Unerwarteter Fehler", exc_info=exc)
            self.set_status(f"Unerwarteter Fehler: {exc}")
            messagebox.showerror("Unerwarteter Fehler", f"{exc}\n\nDetails stehen in logs/app.log.")

    def _on_status(self, statuses: dict) -> None:
        for account_id, status in statuses.items():
            self.connections[account_id] = status
        for account_id in list(self.connections):
            if account_id not in statuses:
                self.connections[account_id] = "closed"
        self.refresh_state()

    def _on_username(self, account_id: str, username: str) -> None:
        self.refresh_accounts()
        if account_id == self.selected_id:
            self.refresh_data()
        self.refresh_state()
        self.set_status(f"Username erkannt: @{username}")

    # ------------------------------------------------------------------ Aktionen
    def open_account(self) -> None:
        account = self.account
        if account is None:
            messagebox.showinfo("Kein Account", "Bitte lege zuerst einen Account an.")
            return
        account_id = account["id"]

        def job(browser, _stop_event, _progress):
            browser.bring_to_front()
            return browser.session_status()

        def done(status: str) -> None:
            self.connections[account_id] = status
            self.refresh_state()

        self.run_account_task("Öffne Instagram im Browser …", job, on_success=done)

    def navigate_account(self, url: str) -> None:
        account = self.account
        if account is None:
            return
        account_id = account["id"]

        def job(browser, _stop_event, _progress):
            browser.navigate(url)
            return browser.session_status()

        def done(status: str) -> None:
            self.connections[account_id] = status
            self.refresh_state()

        self.run_account_task("Öffne Instagram-Seite …", job, on_success=done)

    def open_profile_page(self) -> None:
        account = self.account
        if account is None:
            return
        username = (account.get("username") or "").strip()
        if not username:
            messagebox.showinfo(
                "Username fehlt",
                "Bitte öffne den Account, melde dich an und warte auf die Erkennung – "
                "oder benenne den Account über „Umbenennen“.")
            return
        self.navigate_account(f"https://www.instagram.com/{username}/")

    def sync_now(self, after=None) -> None:
        if self.busy:
            return
        account = self.account
        if account is None:
            messagebox.showinfo("Kein Account", "Bitte lege zuerst einen Account an.")
            return
        if not (account.get("username") or "").strip():
            messagebox.showwarning(
                "Username fehlt",
                "Für diesen Account ist noch kein Instagram-Username gespeichert. "
                "Öffne den Account und melde dich an oder benenne ihn um.")
            return
        if self.connection != "logged_in":
            messagebox.showwarning(
                "Nicht angemeldet",
                "Bitte öffne den Account und melde dich im Browserfenster an. "
                "Danach kannst du synchronisieren.")
            return

        account_id = account["id"]

        def job(browser, stop_event, progress):
            return self.follower_manager.sync_from_browser(account_id, browser, stop_event, progress)

        def ok(summary) -> None:
            self.refresh_data()
            if summary.complete:
                self.set_status(f"Synchronisiert: {summary.followers} Follower, "
                                f"{summary.following} Following.")
            else:
                messagebox.showwarning("Unvollständig", summary.note)
            if after:
                after(summary)

        self.run_account_task("Synchronisiere Follower und Following …", job, ok)

    def opened_accounts(self) -> list[dict]:
        """Bereits geöffnete Accounts (Browser offen – angemeldet oder nicht)."""
        open_ids = {account_id for account_id, status in self.connections.items()
                    if status in ("logged_in", "logged_out")}
        return [account for account in self.account_manager.list()
                if account["id"] in open_ids]

    def start_batch_sync(self) -> None:
        """Synchronisiert alle bereits geöffneten Accounts nacheinander."""
        if self.busy:
            return
        accounts = self.opened_accounts()
        if not accounts:
            messagebox.showinfo(
                "Batch-Synchronisierung",
                "Es sind keine Accounts geöffnet. Öffne die gewünschten Accounts zuerst "
                "über „Konto öffnen / anmelden“.")
            return
        account_ids = [account["id"] for account in accounts]
        self._set_busy(True, f"Batch-Synchronisierung: {len(account_ids)} Account(s) …")

        def job(browser, account_id, stop_event, progress):
            return self.follower_manager.sync_from_browser(account_id, browser, stop_event,
                                                           progress)

        self.worker.submit_batch(account_ids, job,
                                 on_progress=self._batch_progress,
                                 on_done=self._batch_finished)

    def _batch_progress(self, position: int, total: int, account_id: str,
                        message: str, fraction: float | None) -> None:
        account = self.db.get_account(account_id)
        username = (account.get("username") or "").strip() if account else ""
        name = f"@{username}" if username else "Account"
        step = (position - 1 + (fraction if fraction is not None else 0.0)) / max(1, total)
        self.set_progress(f"Batch-Sync {position}/{total} · {name}: {message}",
                          max(0.0, min(1.0, step)))

    def _batch_finished(self, results: list[BatchSyncResult]) -> None:
        """Zeigt die Zusammenfassung; einzelne Fehler haben den Lauf nicht gestoppt."""
        self._set_busy(False)
        self.refresh_data()
        self.refresh_state()
        report = BatchSyncReport(results)
        counts = report.counts()
        self.set_status(
            f"Batch-Sync beendet: {counts['complete']} vollständig, "
            f"{counts['incomplete']} unvollständig, {counts['skipped']} übersprungen, "
            f"{counts['error']} Fehler.")
        text = report.summary()
        if counts["error"] or counts["incomplete"] or counts["skipped"] or counts["cancelled"]:
            messagebox.showwarning("Batch-Synchronisierung", text)
        else:
            messagebox.showinfo("Batch-Synchronisierung", text)

    def import_export(self) -> None:
        if self.busy:
            return
        account = self.account
        if account is None:
            messagebox.showinfo("Kein Account", "Bitte lege zuerst einen Account an.")
            return
        dialog = ExportSourceDialog(self)
        self.wait_window(dialog)
        if dialog.path is None:
            return
        try:
            summary = self.follower_manager.import_from_export(account["id"], dialog.path)
        except AppError as exc:
            messagebox.showerror("Import fehlgeschlagen", exc.message)
            return
        except Exception as exc:  # noqa: BLE001
            log.exception("Export-Import fehlgeschlagen")
            messagebox.showerror("Import fehlgeschlagen", f"Unerwarteter Fehler: {exc}")
            return
        self.refresh_data()
        self.refresh_state()
        self.set_status(f"Export importiert: {summary.followers} Follower, "
                        f"{summary.following} Following.")
        messagebox.showinfo(
            "Export importiert",
            f"{summary.followers} Follower und {summary.following} Following wurden "
            f"für {account_label(account)} importiert.\n\n"
            "Hinweis: Export-Daten sind ein Schnappschuss vom Exportzeitpunkt.")

    # ------------------------------------------------------------------ Entfolgen
    def start_unfollow_all(self) -> None:
        """Nicht-Follower entfolgen: erst aktuelle Daten holen, dann Vorschau und Bestätigung."""
        if self.busy:
            return
        if self.connection != "logged_in":
            messagebox.showwarning(
                "Nicht angemeldet",
                "Bitte öffne den Account und melde dich im Browserfenster an.")
            return
        self.sync_now(after=lambda summary: self._open_preview(None) if summary.complete else None)

    def start_unfollow(self, selected: list[str]) -> None:
        if self.busy:
            return
        if self.connection != "logged_in":
            messagebox.showwarning(
                "Nicht angemeldet",
                "Bitte öffne den Account und melde dich im Browserfenster an.")
            return
        self._open_preview(selected)

    def _open_preview(self, selected: list[str] | None) -> None:
        account = self.account
        if account is None:
            return
        try:
            plan = self.unfollow_manager.build_plan(account["id"], selected)
        except AppError as exc:
            messagebox.showwarning("Entfolgen nicht möglich", exc.message)
            return
        if not plan.candidates:
            extra = (f"\n{len(plan.protected)} Account(s) sind durch die Ausnahmeliste "
                     "geschützt.") if plan.protected else ""
            messagebox.showinfo("Nichts zu tun",
                                "Es gibt keine Accounts, die entfolgt werden könnten." + extra)
            return
        if plan.quota <= 0:
            messagebox.showwarning(
                "Limit erreicht",
                "Das Tageslimit für Entfolgen-Aktionen ist erreicht. "
                "Bitte versuche es später erneut.")
            return
        dialog = UnfollowPreviewDialog(self, plan)
        self.wait_window(dialog)
        if not dialog.confirmed:
            self.set_status("Entfolgen abgebrochen – es wurde nichts verändert.")
            return

        account_id = account["id"]

        def job(browser, stop_event, progress):
            return self.unfollow_manager.execute(account_id, plan, browser, stop_event, progress)

        self.run_account_task("Entfolge Accounts …", job, on_success=self._show_report)

    def _show_report(self, report: UnfollowReport) -> None:
        self.refresh_data()
        self.refresh_state()
        text = report.summary()
        done = report.count(UnfollowOutcome.UNFOLLOWED)
        self.set_status(f"Entfolgen beendet: {done} Account(s) entfolgt.")
        if report.stopped_reason and "Benutzer" not in report.stopped_reason \
                and "Limit" not in report.stopped_reason:
            messagebox.showwarning("Entfolgen angehalten", text)
        else:
            messagebox.showinfo("Entfolgen beendet", text)

    # ------------------------------------------------------------------ Beenden
    def _on_close(self) -> None:
        if self.busy and not messagebox.askyesno(
                "Beenden", "Es läuft noch ein Vorgang. Wirklich beenden?"):
            return
        self.worker.shutdown()
        self.db.close()
        self.destroy()


def run() -> None:
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("dark-blue")
    App().mainloop()

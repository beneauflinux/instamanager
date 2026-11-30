"""Diagnose: Selbsttest für System, Datenbank, Ordner, Sessions und Instagram-Oberfläche."""
from __future__ import annotations

import threading
from datetime import datetime

import customtkinter as ctk

from core.diagnostics import ERROR, INFO, OK, WARNING, DiagnosticCheck, run_local_checks
from core.errors import AppError, BrowserClosedError, NotLoggedInError, SecurityCheckError
from gui.base import BaseView
from gui.theme import COLORS, font

AREA_ORDER = ("System", "Datenbank", "Dateien", "Sessions", "Instagram-Oberfläche")
STATUS_ICON = {OK: "✓", WARNING: "⚠", ERROR: "✖", INFO: "ℹ"}
STATUS_COLOR = {OK: COLORS["success"], WARNING: COLORS["warning"],
                ERROR: COLORS["danger"], INFO: COLORS["muted"]}


class DiagnosticsView(BaseView):
    """Führt lokale Prüfungen und den Instagram-Oberflächentest aus und zeigt klare Hinweise."""

    def __init__(self, master, app):
        super().__init__(master, app)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        self._local: list[DiagnosticCheck] = []
        self._ui: list[DiagnosticCheck] = []
        self._local_running = False
        self._ui_running = False
        self._has_run = False
        self._ui_account_id: str | None = None

        ctk.CTkLabel(self, text="Diagnose", font=font(26, True)).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            self,
            text="Prüft Playwright/Chromium, Datenbank, Ordner und offene Sessions. Der "
                 "Oberflächentest öffnet das Profil des ausgewählten Accounts und erkennt, ob "
                 "Instagram noch zu den Selektoren passt – er ändert nichts.",
            font=font(13), text_color=COLORS["muted"], wraplength=900, justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(0, 10))

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.local_button = ctk.CTkButton(
            bar, text="System & Datenbank prüfen", width=210, fg_color=COLORS["card_hover"],
            hover_color=COLORS["border"], command=self.run_local_checks)
        self.local_button.pack(side="left", padx=(0, 8))
        self.ui_button = ctk.CTkButton(
            bar, text="Instagram-Oberfläche testen", width=230, command=self.run_ui_test)
        self.ui_button.pack(side="left")
        self.status_label = ctk.CTkLabel(bar, text="", text_color=COLORS["muted"])
        self.status_label.pack(side="right")

        self.scroll = ctk.CTkScrollableFrame(self, fg_color=COLORS["card"], corner_radius=12)
        self.scroll.grid(row=3, column=0, sticky="nsew")
        self.scroll.grid_columnconfigure(0, weight=1)
        self._render()

    # ------------------------------------------------------------------ Lebenszyklus
    def on_show(self) -> None:
        if not self._has_run and not self._local_running:
            self.run_local_checks()

    def refresh_data(self) -> None:
        if not self._ui_running and self.app.account_id != self._ui_account_id:
            self._ui = []
            self._ui_account_id = self.app.account_id
            self._render()
        self.refresh_state()

    def refresh_state(self) -> None:
        busy = self.app.busy
        has_account = self.app.account is not None
        self.local_button.configure(state="disabled" if self._local_running else "normal")
        self.ui_button.configure(
            state="disabled" if (busy or self._ui_running or not has_account) else "normal")
        if self._ui_running:
            self.status_label.configure(text="Oberflächentest läuft …",
                                        text_color=COLORS["muted"])
        elif self._local_running:
            self.status_label.configure(text="Prüfe System und Datenbank …",
                                        text_color=COLORS["muted"])

    # ------------------------------------------------------------------ Lokale Prüfungen
    def run_local_checks(self) -> None:
        if self._local_running:
            return
        self._local_running = True
        self._render()
        self.refresh_state()
        sessions = dict(self.app.connections)
        threading.Thread(target=self._collect_local, args=(sessions,),
                         name="Diagnostics", daemon=True).start()

    def _collect_local(self, sessions: dict[str, str]) -> None:
        try:
            checks = run_local_checks(self.app.db, sessions)
        except Exception as exc:  # noqa: BLE001 - Diagnose darf selbst nicht abstürzen
            checks = [DiagnosticCheck("System", "Selbsttest", ERROR,
                                      f"Unerwarteter Fehler: {exc}")]
        self.app.post(self._show_local, checks)

    def _show_local(self, checks: list[DiagnosticCheck]) -> None:
        self._local = list(checks)
        self._local_running = False
        self._has_run = True
        self.status_label.configure(text=f"Zuletzt geprüft: {datetime.now():%H:%M:%S}",
                                    text_color=COLORS["muted"])
        self._render()
        self.refresh_state()

    # ------------------------------------------------------------------ Oberflächentest
    def run_ui_test(self) -> None:
        if self.app.busy or self._ui_running:
            return
        if self.app.account is None:
            self.status_label.configure(text="Bitte wähle links einen Account aus.",
                                        text_color=COLORS["warning"])
            return
        self._ui_running = True
        self._ui_account_id = self.app.account_id
        self._ui = []
        self.status_label.configure(text="Oberflächentest läuft …", text_color=COLORS["muted"])
        self._render()
        self.refresh_state()
        if not self.app.run_ui_self_test(self._show_ui):
            self._ui_running = False
            self.refresh_state()

    def _show_ui(self, checks, error) -> None:
        self._ui_running = False
        self._ui_account_id = self.app.account_id
        self._ui = [self._error_check(error)] if error is not None else list(checks or [])
        self.status_label.configure(text=f"Oberfläche getestet: {datetime.now():%H:%M:%S}",
                                    text_color=COLORS["muted"])
        self._render()
        self.refresh_state()

    @staticmethod
    def _error_check(error) -> DiagnosticCheck:
        area = "Instagram-Oberfläche"
        if isinstance(error, NotLoggedInError):
            return DiagnosticCheck(area, "Anmeldung", ERROR, "Nicht angemeldet.",
                                   "Bitte im Browserfenster anmelden und den Test wiederholen.")
        if isinstance(error, BrowserClosedError):
            return DiagnosticCheck(area, "Browser", ERROR, "Der Browser wurde geschlossen.",
                                   "Account erneut öffnen und den Test wiederholen.")
        if isinstance(error, SecurityCheckError):
            return DiagnosticCheck(
                area, "Instagram-Warnung", ERROR,
                "Instagram zeigt eine Sicherheitsprüfung oder Warnung.",
                "Bitte nichts automatisieren, die Seite im Browser prüfen und später erneut "
                "versuchen.")
        if isinstance(error, AppError):
            return DiagnosticCheck(area, "Test", ERROR, error.message,
                                   "Bitte den Account im Browser öffnen und prüfen.")
        return DiagnosticCheck(area, "Test", ERROR, f"Unerwarteter Fehler: {error}")

    # ------------------------------------------------------------------ Darstellung
    def _render(self) -> None:
        for child in list(self.scroll.winfo_children()):
            child.destroy()
        checks = self._local + self._ui
        if not checks:
            text = ("Prüfung läuft …" if (self._local_running or self._ui_running)
                    else "Noch nicht geprüft.")
            ctk.CTkLabel(self.scroll, text=text, font=font(13, True),
                         text_color=COLORS["muted"]).grid(
                row=0, column=0, sticky="w", padx=16, pady=16)
            return

        errors = sum(1 for check in checks if check.status == ERROR)
        warnings = sum(1 for check in checks if check.status == WARNING)
        if errors:
            text = f"{errors} Fehler und {warnings} Warnungen – bitte die Hinweise beachten."
            color = COLORS["danger"]
        elif warnings:
            text = f"{warnings} Warnung(en) – bitte die Hinweise unten beachten."
            color = COLORS["warning"]
        else:
            text = "Alle Prüfungen in Ordnung."
            color = COLORS["success"]
        ctk.CTkLabel(self.scroll, text=text, font=font(13, True), text_color=color,
                     anchor="w", justify="left", wraplength=860).grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 8))

        row = 1
        for area in AREA_ORDER:
            items = [check for check in checks if check.area == area]
            if not items:
                continue
            ctk.CTkLabel(self.scroll, text=area.upper(), font=font(11, True),
                         text_color=COLORS["muted"]).grid(
                row=row, column=0, sticky="w", padx=16, pady=(10, 2))
            row += 1
            for check in items:
                self._check_row(check, row)
                row += 1
        if self._local_running or self._ui_running:
            ctk.CTkLabel(self.scroll, text="Weitere Prüfung läuft …", font=font(11),
                         text_color=COLORS["muted"]).grid(
                row=row, column=0, sticky="w", padx=16, pady=8)

    def _check_row(self, check: DiagnosticCheck, row: int) -> None:
        frame = ctk.CTkFrame(self.scroll, fg_color="transparent")
        frame.grid(row=row, column=0, sticky="ew", padx=16, pady=3)
        frame.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(frame, text=STATUS_ICON.get(check.status, "•"), width=22,
                     font=font(14, True),
                     text_color=STATUS_COLOR.get(check.status, COLORS["text"])).grid(
            row=0, column=0, rowspan=3, sticky="n", pady=(1, 0))
        ctk.CTkLabel(frame, text=check.name, font=font(13, True), anchor="w",
                     justify="left").grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(frame, text=check.detail, font=font(12), text_color=COLORS["text"],
                     anchor="w", justify="left", wraplength=720).grid(
            row=1, column=1, sticky="w")
        if check.hint:
            ctk.CTkLabel(frame, text=check.hint, font=font(11), text_color=COLORS["muted"],
                         anchor="w", justify="left", wraplength=720).grid(
                row=2, column=1, sticky="w", pady=(2, 0))

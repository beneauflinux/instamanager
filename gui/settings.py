"""Einstellungen: Browser, Sicherheitslimits, Datenexport und Protokolle."""
from __future__ import annotations

import os
import subprocess
import sys
from tkinter import filedialog, messagebox

import customtkinter as ctk

from core import data_export
from core.accounts import account_label
from core.config import HARD_LIMITS, LOG_DIR
from core.models import STATUS_LABELS
from gui.base import BaseView
from gui.theme import COLORS, font

# (Schlüssel, Beschriftung, Hinweis)
SYNC_FIELDS = [
    ("browser_locale", "Browser-Sprache", "z. B. de-DE oder en-US (gilt beim nächsten Öffnen)"),
    ("scroll_delay_min", "Scroll-Pause min. (s)", "Pause zwischen Scroll-Schritten beim Auslesen"),
    ("scroll_delay_max", "Scroll-Pause max. (s)", ""),
]

SAFETY_FIELDS = [
    ("max_unfollows_per_session", "Max. pro Sitzung",
     "Instagram bewertet Massenaktionen streng – niedrig halten"),
    ("max_unfollows_per_day", "Max. pro 24 Stunden", ""),
    ("unfollow_delay_min", "Pause min. (s)", "Zufällige Pause zwischen zwei Aktionen"),
    ("unfollow_delay_max", "Pause max. (s)", ""),
    ("max_consecutive_errors", "Stopp nach Fehlern in Folge", ""),
]


class SettingsView(BaseView):
    def __init__(self, master, app):
        super().__init__(master, app)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(header, text="Einstellungen", font=font(26, True)).grid(
            row=0, column=0, sticky="w")
        self.account_label = ctk.CTkLabel(header, text="", font=font(13),
                                          text_color=COLORS["muted"])
        self.account_label.grid(row=0, column=1, sticky="e", padx=12)
        ctk.CTkButton(header, text="Einstellungen speichern", width=180,
                      command=self._save).grid(row=0, column=2, sticky="e")

        self.tabs = ctk.CTkTabview(self, fg_color="transparent",
                                   segmented_button_selected_color=COLORS["accent"],
                                   segmented_button_selected_hover_color=COLORS["accent_hover"])
        self.tabs.grid(row=1, column=0, sticky="nsew")
        self.vars: dict[str, ctk.StringVar] = {}

        sync_tab = self.tabs.add("Synchronisierung")
        sync_tab.grid_columnconfigure(0, weight=1)
        self._settings_card(sync_tab, "Browser & Synchronisierung", SYNC_FIELDS)
        ctk.CTkLabel(
            sync_tab, text="Die Browser-Sprache wird beim nächsten Öffnen eines Accounts wirksam.",
            font=font(12), text_color=COLORS["muted"], anchor="w",
        ).grid(row=1, column=0, sticky="w", padx=12, pady=(2, 8))

        safety_tab = self.tabs.add("Sicherheitslimits")
        safety_tab.grid_columnconfigure(0, weight=1)
        self._settings_card(safety_tab, "Entfolgen", SAFETY_FIELDS)
        ctk.CTkLabel(
            safety_tab,
            text="Die harten Obergrenzen im Code bleiben immer aktiv – auch bei höheren Eingaben.",
            font=font(12), text_color=COLORS["muted"], anchor="w",
        ).grid(row=1, column=0, sticky="w", padx=12, pady=(2, 8))

        data_tab = self.tabs.add("Daten & Protokoll")
        data_tab.grid_columnconfigure(0, weight=1)
        data_tab.grid_rowconfigure(1, weight=1)
        self._build_export_card(data_tab)
        self._build_log_card(data_tab)

        self.tabs.set("Synchronisierung")
        self._load_values()
        self._load_log()

    # ------------------------------------------------------------------ Aufbau
    def _settings_card(self, parent, title: str, fields: list[tuple[str, str, str]]) -> None:
        card = ctk.CTkFrame(parent, fg_color=COLORS["card"], corner_radius=14)
        card.grid(row=0, column=0, sticky="ew", padx=6, pady=(8, 6))
        card.grid_columnconfigure(2, weight=1)
        ctk.CTkLabel(card, text=title, font=font(15, True)).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=18, pady=(14, 6))
        for index, (key, label, hint) in enumerate(fields, start=1):
            ctk.CTkLabel(card, text=label).grid(row=index, column=0, sticky="w",
                                                 padx=(18, 10), pady=4)
            var = ctk.StringVar()
            self.vars[key] = var
            ctk.CTkEntry(card, textvariable=var, width=180).grid(
                row=index, column=1, sticky="w", pady=4)
            limit = HARD_LIMITS.get(key)
            hint_text = hint + (f"  (zulässig: {limit[0]} – {limit[1]})" if limit else "")
            ctk.CTkLabel(card, text=hint_text.strip(), text_color=COLORS["muted"],
                         font=font(12)).grid(row=index, column=2, sticky="w", padx=12)
        ctk.CTkLabel(card, text="").grid(row=len(fields) + 1, column=0, pady=2)

    def _build_export_card(self, parent) -> None:
        card = ctk.CTkFrame(parent, fg_color=COLORS["card"], corner_radius=14)
        card.grid(row=0, column=0, sticky="ew", padx=6, pady=(8, 6))
        ctk.CTkLabel(card, text="Datenexport", font=font(15, True)).pack(
            anchor="w", padx=18, pady=(14, 2))
        ctk.CTkLabel(card, text="Gilt für den ausgewählten Account.",
                     font=font(12), text_color=COLORS["muted"]).pack(
            anchor="w", padx=18, pady=(0, 8))
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(anchor="w", padx=14, pady=(0, 14))
        for text, command in (("Follower (CSV)", lambda: self._export_list("followers")),
                              ("Following (CSV)", lambda: self._export_list("following")),
                              ("Nicht-Follower (CSV)", lambda: self._export_list("non_followers")),
                              ("Alles (JSON)", self._export_json)):
            ctk.CTkButton(buttons, text=text, width=160, fg_color=COLORS["card_hover"],
                          hover_color=COLORS["border"], command=command).pack(side="left", padx=4)

    def _build_log_card(self, parent) -> None:
        card = ctk.CTkFrame(parent, fg_color=COLORS["card"], corner_radius=14)
        card.grid(row=1, column=0, sticky="nsew", padx=6, pady=6)
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(2, weight=1)
        ctk.CTkLabel(card, text="Protokolle (letzte 200 Aktionen des Accounts)",
                     font=font(15, True)).grid(row=0, column=0, sticky="w",
                                               padx=18, pady=(14, 6))
        bar = ctk.CTkFrame(card, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="w", padx=14)
        ctk.CTkButton(bar, text="Aktualisieren", width=130, fg_color=COLORS["card_hover"],
                      hover_color=COLORS["border"], command=self._load_log).pack(
            side="left", padx=4)
        ctk.CTkButton(bar, text="Als CSV exportieren", width=160, fg_color=COLORS["card_hover"],
                      hover_color=COLORS["border"], command=self._export_log).pack(
            side="left", padx=4)
        ctk.CTkButton(bar, text="Log-Ordner öffnen", width=150, fg_color=COLORS["card_hover"],
                      hover_color=COLORS["border"], command=self._open_log_dir).pack(
            side="left", padx=4)
        self.log_box = ctk.CTkTextbox(card, height=260, font=("Consolas", 12))
        self.log_box.grid(row=2, column=0, sticky="nsew", padx=18, pady=(10, 16))
        self.log_box.configure(state="disabled")

    # ------------------------------------------------------------------ Werte
    def _load_values(self) -> None:
        settings = self.app.db.get_settings()
        for key, var in self.vars.items():
            value = settings[key]
            var.set(f"{value:g}" if isinstance(value, float) else str(value))

    def _save(self) -> None:
        self.app.db.set_settings({key: var.get() for key, var in self.vars.items()})
        self._load_values()  # zeigt die tatsächlich gespeicherten (ggf. begrenzten) Werte
        messagebox.showinfo("Einstellungen", "Gespeichert. Werte außerhalb des zulässigen "
                                             "Bereichs wurden automatisch angepasst.")

    def refresh_data(self) -> None:
        self.account_label.configure(
            text=account_label(self.app.account) if self.app.account else "Kein Account")
        self._load_values()
        self._load_log()

    # ------------------------------------------------------------------ Export
    def _export_list(self, which: str) -> None:
        account_id = self.app.account_id
        if not account_id:
            messagebox.showinfo("Export", "Bitte wähle zuerst einen Account aus.")
            return
        manager = self.app.follower_manager
        if which == "followers":
            names = self.app.db.get_list(account_id, "followers")
        elif which == "following":
            names = self.app.db.get_list(account_id, "following")
        else:
            names = manager.get_comparison(account_id).not_following_back
        if not names:
            messagebox.showinfo("Export", "Keine Daten vorhanden.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv",
                                            initialfile=f"{which}.csv",
                                            filetypes=[("CSV", "*.csv")])
        if path:
            count = data_export.export_usernames_csv(path, names)
            messagebox.showinfo("Export", f"{count} Einträge exportiert.")

    def _export_json(self) -> None:
        account_id = self.app.account_id
        if not account_id:
            messagebox.showinfo("Export", "Bitte wähle zuerst einen Account aus.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".json",
                                            initialfile="instagram_daten.json",
                                            filetypes=[("JSON", "*.json")])
        if path:
            data_export.export_all_json(path, self.app.db, account_id)
            messagebox.showinfo("Export", "Alle Daten des Accounts wurden exportiert.")

    def _export_log(self) -> None:
        account_id = self.app.account_id
        if not account_id:
            messagebox.showinfo("Export", "Bitte wähle zuerst einen Account aus.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv",
                                            initialfile="aktionsprotokoll.csv",
                                            filetypes=[("CSV", "*.csv")])
        if path:
            count = data_export.export_actions_csv(path, self.app.db, account_id)
            messagebox.showinfo("Export", f"{count} Protokolleinträge exportiert.")

    # ------------------------------------------------------------------ Protokoll
    def _load_log(self) -> None:
        account_id = self.app.account_id
        rows = self.app.db.recent_actions(200, account_id=account_id) if account_id else []
        lines = []
        for row in rows:
            status = STATUS_LABELS.get(row["status"], row["status"])
            user = f"@{row['username']}" if row["username"] else "-"
            detail = f" – {row['details']}" if row["details"] else ""
            lines.append(f"{row['created_at'].replace('T', ' ')} | {row['action']} | "
                         f"{user} | {status}{detail}")
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.insert("1.0", "\n".join(lines) if lines
                            else ("Noch keine Aktionen protokolliert." if account_id
                                  else "Kein Account ausgewählt."))
        self.log_box.configure(state="disabled")

    def _open_log_dir(self) -> None:
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(LOG_DIR))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(LOG_DIR)])
            else:
                subprocess.Popen(["xdg-open", str(LOG_DIR)])
        except Exception as exc:
            messagebox.showerror("Log-Ordner", f"Konnte den Ordner nicht öffnen:\n{exc}")

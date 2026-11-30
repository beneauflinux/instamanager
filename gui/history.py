"""Verlauf: neue Follower, verlorene Follower und eigene Entfolgungen."""
from __future__ import annotations

import webbrowser

import customtkinter as ctk
from tkinter import ttk

from gui.base import BaseView
from gui.theme import COLORS, font

# Anzeige-Filter -> interner Schlüssel aus database.database.HISTORY_KINDS
FILTERS = {
    "Alle": None,
    "Mir entfolgt": "followers_lost",
    "Neue Follower": "followers_gained",
    "Ich folge nicht mehr": "following_lost",
    "Neu gefolgt": "following_gained",
}

KIND_TEXT = {
    "followers_lost": "Hat dir entfolgt",
    "followers_gained": "Neuer Follower",
    "following_lost": "Du folgst nicht mehr",
    "following_gained": "Du folgst jetzt",
}

MAX_EVENTS = 500


class HistoryView(BaseView):
    def __init__(self, master, app):
        super().__init__(master, app)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        ctk.CTkLabel(self, text="Verlauf", font=font(26, True)).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            self,
            text="Änderungen aus Synchronisierungen und Importen. Der erste Abgleich setzt den "
                 "Ausgangsstand; unvollständige Läufe werden nicht gewertet.",
            font=font(13), text_color=COLORS["muted"],
        ).grid(row=1, column=0, sticky="w", pady=(0, 10))

        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.filter = ctk.CTkSegmentedButton(
            toolbar, values=list(FILTERS), command=lambda _value: self._reload())
        self.filter.set("Alle")
        self.filter.pack(side="left", padx=(0, 10))
        self.refresh_button = ctk.CTkButton(
            toolbar, text="Aktualisieren", width=130, fg_color=COLORS["card_hover"],
            hover_color=COLORS["border"], command=self._reload)
        self.refresh_button.pack(side="left")
        self.count_label = ctk.CTkLabel(toolbar, text="", text_color=COLORS["muted"])
        self.count_label.pack(side="right")

        table = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=12)
        table.grid(row=3, column=0, sticky="nsew")
        self.tree = ttk.Treeview(table, columns=("when", "event", "user"), show="headings",
                                 style="Dark.Treeview")
        self.tree.heading("when", text="Datum")
        self.tree.heading("event", text="Ereignis")
        self.tree.heading("user", text="Benutzername")
        self.tree.column("when", width=190, stretch=False)
        self.tree.column("event", width=230, stretch=False)
        self.tree.column("user", width=320)
        scrollbar = ctk.CTkScrollbar(table, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y", padx=(0, 4), pady=8)
        self.tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        self.tree.tag_configure("lost", foreground=COLORS["warning"])
        self.tree.tag_configure("gained", foreground=COLORS["success"])
        self.tree.bind("<Double-1>", self._open_profile)

    # ------------------------------------------------------------------ Daten
    def refresh_data(self) -> None:
        self._reload()

    def refresh_state(self) -> None:
        state = "normal" if self.app.account_id else "disabled"
        self.refresh_button.configure(state=state)
        self.filter.configure(state=state)
        if not self.app.account_id:
            self.count_label.configure(text="Kein Account ausgewählt")

    def _reload(self) -> None:
        account_id = self.app.account_id
        self.tree.delete(*self.tree.get_children())
        if not account_id:
            self.count_label.configure(text="Kein Account ausgewählt")
            return
        kind = FILTERS.get(self.filter.get())
        events = self.app.db.list_relationship_events(account_id, kind, MAX_EVENTS)
        for event in events:
            event_key = f"{event['list_type']}_{event['direction']}"
            self.tree.insert(
                "", "end", iid=str(event["id"]),
                values=(event["created_at"].replace("T", " "),
                        KIND_TEXT.get(event_key, event_key),
                        f"@{event['username']}"),
                tags=("lost" if event["direction"] == "lost" else "gained",),
            )
        total = self.app.db.count_relationship_events(account_id)
        suffix = f" – neueste {len(events)}" if total > len(events) else ""
        self.count_label.configure(text=f"{total} Ereignis(se){suffix}")

    def _open_profile(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        values = self.tree.item(selection[0], "values")
        if len(values) >= 3 and values[2].startswith("@"):
            webbrowser.open(f"https://www.instagram.com/{values[2][1:]}/")

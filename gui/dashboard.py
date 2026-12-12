"""Dashboard: Statistiken, Verbindungsstatus, letzte Synchronisierung und Schnellzugriffe."""
from __future__ import annotations

import customtkinter as ctk

from core.accounts import account_label
from gui.base import BaseView
from gui.theme import COLORS, font

CONNECTION_TEXT = {
    "closed": ("Browser geschlossen", COLORS["muted"]),
    "logged_out": ("Nicht angemeldet – bitte im Browser anmelden", COLORS["warning"]),
    "logged_in": ("Mit Instagram verbunden", COLORS["success"]),
}


class StatCard(ctk.CTkFrame):
    def __init__(self, master, title: str, accent: str):
        super().__init__(master, fg_color=COLORS["card"], corner_radius=14)
        self.value_label = ctk.CTkLabel(self, text="–", font=font(30, True), text_color=accent)
        self.value_label.pack(anchor="w", padx=18, pady=(12, 0))
        self.title_label = ctk.CTkLabel(self, text=title, font=font(12),
                                        text_color=COLORS["muted"])
        self.title_label.pack(anchor="w", padx=18, pady=(0, 12))

    def set(self, value) -> None:
        if isinstance(value, int):
            self.value_label.configure(text=f"{value:,}".replace(",", "."))
        else:
            self.value_label.configure(text=str(value))


class DashboardView(BaseView):
    def __init__(self, master, app):
        super().__init__(master, app)
        for column in range(3):
            self.grid_columnconfigure(column, weight=1, uniform="cards")

        ctk.CTkLabel(self, text="Dashboard", font=font(26, True)).grid(
            row=0, column=0, sticky="w")
        self.account_label = ctk.CTkLabel(self, text="", font=font(13),
                                          text_color=COLORS["muted"])
        self.account_label.grid(row=0, column=1, columnspan=2, sticky="e")

        self.cards = {
            "followers": StatCard(self, "Follower", COLORS["accent"]),
            "following": StatCard(self, "Folge ich", COLORS["accent"]),
            "mutual": StatCard(self, "Gegenseitige Follows", COLORS["success"]),
            "non_followers": StatCard(self, "Folgen mir nicht zurück", COLORS["warning"]),
            "fans": StatCard(self, "Ich folge nicht zurück", COLORS["muted"]),
            "protected": StatCard(self, "Geschützt (global)", COLORS["success"]),
        }
        for index, card in enumerate(self.cards.values()):
            card.grid(row=1 + index // 3, column=index % 3, sticky="nsew", padx=6, pady=6)

        status = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=14)
        status.grid(row=3, column=0, columnspan=3, sticky="ew", padx=6, pady=(12, 6))
        status.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(status, text="Instagram-Verbindung", font=font(12),
                     text_color=COLORS["muted"]).grid(
            row=0, column=0, sticky="w", padx=18, pady=(12, 2))
        self.connection_label = ctk.CTkLabel(status, text="", font=font(15, True))
        self.connection_label.grid(row=1, column=0, sticky="w", padx=18, pady=(0, 12))
        ctk.CTkLabel(status, text="Letzte Synchronisierung", font=font(12),
                     text_color=COLORS["muted"]).grid(
            row=0, column=1, sticky="w", padx=18, pady=(12, 2))
        self.sync_label = ctk.CTkLabel(status, text="", font=font(13), justify="left",
                                       anchor="w")
        self.sync_label.grid(row=1, column=1, sticky="w", padx=18, pady=(0, 12))

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=4, column=0, columnspan=3, sticky="w", padx=6, pady=(8, 0))
        self.open_button = ctk.CTkButton(
            actions, text="Konto öffnen / anmelden", width=210, height=40,
            fg_color=COLORS["accent"], hover_color=COLORS["accent_hover"],
            command=lambda: self.app.open_account())
        self.open_button.pack(side="left", padx=(0, 10))
        self.sync_button = ctk.CTkButton(actions, text="Jetzt synchronisieren", width=200,
                                         height=40, command=self.app.sync_now)
        self.sync_button.pack(side="left", padx=(0, 10))
        self.import_button = ctk.CTkButton(
            actions, text="Instagram-Export importieren …", width=230, height=40,
            fg_color=COLORS["card_hover"], hover_color=COLORS["border"],
            command=self.app.import_export)
        self.import_button.pack(side="left")

        batch_bar = ctk.CTkFrame(self, fg_color="transparent")
        batch_bar.grid(row=5, column=0, columnspan=3, sticky="ew", padx=6, pady=(10, 0))
        self.batch_button = ctk.CTkButton(
            batch_bar, text="Alle geöffneten synchronisieren", width=290, height=36,
            fg_color=COLORS["card_hover"], hover_color=COLORS["border"],
            command=self.app.start_batch_sync)
        self.batch_button.pack(side="left")
        self.batch_hint = ctk.CTkLabel(
            batch_bar, text="Nacheinander, mit Fortschritt – Fehler stoppen die übrigen nicht.",
            font=font(11), text_color=COLORS["muted"])
        self.batch_hint.pack(side="left", padx=12)

        quick = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=14)
        quick.grid(row=6, column=0, columnspan=3, sticky="ew", padx=6, pady=(12, 0))
        quick.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(quick, text="BROWSER-SCHNELLZUGRIFF", font=font(11, True),
                     text_color=COLORS["muted"]).grid(
            row=0, column=0, sticky="w", padx=18, pady=(12, 4))
        self.quick_buttons: list[ctk.CTkButton] = []
        bar = ctk.CTkFrame(quick, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="w", padx=14, pady=(0, 12))
        for label, url in (
            ("Startseite", "https://www.instagram.com/"),
            ("Profil", None),
            ("Nachrichten", "https://www.instagram.com/direct/inbox/"),
            ("Reels", "https://www.instagram.com/reels/"),
            ("Explore", "https://www.instagram.com/explore/"),
        ):
            button = ctk.CTkButton(
                bar, text=label, width=120, height=34,
                fg_color=COLORS["card_hover"], hover_color=COLORS["border"],
                command=(self.app.open_profile_page if url is None
                         else (lambda target=url: self.app.navigate_account(target))))
            button.pack(side="left", padx=4)
            self.quick_buttons.append(button)

    # ------------------------------------------------------------------ Daten
    def refresh_data(self) -> None:
        account = self.app.account
        self.account_label.configure(text=account_label(account) if account else "Kein Account")
        if account is None:
            for card in self.cards.values():
                card.set("–")
            self.sync_label.configure(
                text="Noch kein Account angelegt – links „+ Account hinzufügen“.",
                text_color=COLORS["muted"])
            return

        stats = self.app.follower_manager.get_stats(account["id"])
        for key, card in self.cards.items():
            card.set(stats[key])
        sync = stats["last_sync"]
        if sync is None:
            self.sync_label.configure(
                text="Noch keine Daten – bitte synchronisieren oder Export importieren.",
                text_color=COLORS["muted"])
            return
        source = "Instagram-Export" if sync["source"] == "export" else "Browser"
        when = sync["created_at"].replace("T", " ")
        if sync["complete"]:
            text, color = f"{when} · Quelle: {source} · vollständig ✓", COLORS["text"]
        else:
            last_complete = stats["last_complete_sync"]
            if last_complete is not None:
                kept = ("Letzter vollständiger Sync: "
                        f"{last_complete['created_at'].replace('T', ' ')}"
                        " · Listen bleiben erhalten")
            else:
                kept = "Noch kein vollständiger Sync vorhanden"
            text = (f"{when} · Quelle: {source} · UNVOLLSTÄNDIG – Entfolgen gesperrt\n"
                    f"{kept}")
            color = COLORS["warning"]
        self.sync_label.configure(text=text, text_color=color)

    def refresh_state(self) -> None:
        account = self.app.account
        status = self.app.connection if account else "closed"
        text, color = CONNECTION_TEXT.get(status, CONNECTION_TEXT["closed"])
        self.connection_label.configure(text=text, text_color=color)

        busy = self.app.busy
        has_account = account is not None
        connected = status == "logged_in"
        self.open_button.configure(
            text="Browser anzeigen" if connected else "Konto öffnen / anmelden",
            state="normal" if (has_account and not busy) else "disabled")
        self.sync_button.configure(
            state="normal" if (connected and has_account and not busy) else "disabled")
        self.import_button.configure(
            state="normal" if (has_account and not busy) else "disabled")
        open_count = len(self.app.opened_accounts())
        self.batch_button.configure(
            text=(f"Alle geöffneten synchronisieren ({open_count})" if open_count
                  else "Alle geöffneten synchronisieren"),
            state="normal" if (open_count and not busy) else "disabled")
        for button in self.quick_buttons:
            button.configure(state="normal" if (has_account and not busy) else "disabled")

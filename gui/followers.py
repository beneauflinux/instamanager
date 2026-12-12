"""Listenansichten: Nicht-Follower, Follower, Following (Suche, Filter, Mehrfachauswahl)."""
from __future__ import annotations

import webbrowser
from tkinter import messagebox, ttk

import customtkinter as ctk

from core.utils import sync_notice_text
from gui.base import BaseView
from gui.theme import COLORS, font


class UserListView(BaseView):
    """Generische, durchsuchbare Benutzerliste auf Basis von ttk.Treeview (schnell auch bei vielen Tausend Zeilen)."""

    title = "Liste"
    subtitle = ""
    filters: tuple[str, ...] = ()

    def __init__(self, master, app):
        super().__init__(master, app)
        self.grid_columnconfigure(0, weight=1)
        self._items: list[str] = []
        self._followers: set[str] = set()
        self._following: set[str] = set()
        self._whitelist: set[str] = set()
        self._search_job = None

        ctk.CTkLabel(self, text=self.title, font=font(26, True)).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(self, text=self.subtitle, font=font(13), text_color=COLORS["muted"]).grid(
            row=1, column=0, sticky="w", pady=(0, 10))

        self.notice = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=8,
                                   border_width=1, border_color=COLORS["warning"])
        self.notice_label = ctk.CTkLabel(
            self.notice, text="", font=font(12), text_color=COLORS["warning"],
            justify="left", anchor="w", wraplength=720)
        self.notice_label.pack(fill="x", padx=12, pady=8)
        self.notice.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.notice.grid_remove()

        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        self.search_var = ctk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._schedule_filter())
        ctk.CTkEntry(toolbar, textvariable=self.search_var, placeholder_text="Suchen …",
                     width=240).pack(side="left", padx=(0, 10))
        self.filter_button = None
        if self.filters:
            self.filter_button = ctk.CTkSegmentedButton(
                toolbar, values=list(self.filters), command=lambda _value: self._reload_items())
            self.filter_button.set(self.filters[0])
            self.filter_button.pack(side="left", padx=(0, 10))
        self.count_label = ctk.CTkLabel(toolbar, text="", text_color=COLORS["muted"])
        self.count_label.pack(side="right")

        self.actions = ctk.CTkFrame(self, fg_color="transparent")
        self.build_actions(self.actions)

        table = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=12)
        table.grid(row=5, column=0, sticky="nsew")
        self.grid_rowconfigure(5, weight=1)
        self.grid_rowconfigure(4, weight=0)
        self.tree = ttk.Treeview(table, columns=("user", "status"), show="headings",
                                 style="Dark.Treeview", selectmode="extended")
        self.tree.heading("user", text="Benutzername")
        self.tree.heading("status", text="Status")
        self.tree.column("user", width=320)
        self.tree.column("status", width=260)
        scrollbar = ctk.CTkScrollbar(table, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y", padx=(0, 4), pady=8)
        self.tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        self.tree.bind("<Double-1>", self._open_profile)

    # ------------------------------------------------------------------ Hooks für Unterklassen
    def build_actions(self, bar) -> None:
        """Optional: Aktionsleiste füllen. Standard: keine Aktionen."""

    def load_items(self, filter_name: str) -> list[str]:
        raise NotImplementedError

    def status_of(self, username: str) -> str:
        parts = []
        if username in self._followers and username in self._following:
            parts.append("Gegenseitig")
        elif username in self._following:
            parts.append("Folgt mir nicht zurück")
        elif username in self._followers:
            parts.append("Ich folge nicht zurück")
        if username in self._whitelist:
            parts.append("🛡 geschützt")
        return " · ".join(parts)

    # ------------------------------------------------------------------ Daten
    def refresh_data(self) -> None:
        account_id = self.app.account_id
        if account_id:
            self._followers = set(self.app.db.get_list(account_id, "followers"))
            self._following = set(self.app.db.get_list(account_id, "following"))
        else:
            self._followers = set()
            self._following = set()
        self._whitelist = self.app.whitelist.snapshot()
        self._reload_items()
        self._refresh_sync_notice()

    def _refresh_sync_notice(self) -> None:
        account_id = self.app.account_id
        text = None
        if account_id:
            text = sync_notice_text(self.app.db.last_sync(account_id),
                                    self.app.db.last_complete_sync(account_id))
        if text is None:
            self.notice.grid_remove()
            return
        self.notice_label.configure(text=text)
        self.notice.grid()

    def _current_filter(self) -> str:
        return self.filter_button.get() if self.filter_button else ""

    def _reload_items(self) -> None:
        self._items = self.load_items(self._current_filter()) if self.app.account_id else []
        self._apply_filter()

    def _schedule_filter(self) -> None:
        if self._search_job is not None:
            self.after_cancel(self._search_job)
        self._search_job = self.after(200, self._apply_filter)

    def _apply_filter(self) -> None:
        self._search_job = None
        query = self.search_var.get().strip().lower().lstrip("@")
        visible = [u for u in self._items if query in u] if query else self._items
        self.tree.delete(*self.tree.get_children())
        for username in visible:
            self.tree.insert("", "end", iid=username,
                             values=(f"@{username}", self.status_of(username)))
        self.count_label.configure(
            text=f"{len(visible):,} von {len(self._items):,} angezeigt".replace(",", "."))

    # ------------------------------------------------------------------ Hilfen
    def selected_usernames(self) -> list[str]:
        return list(self.tree.selection())

    def select_all(self) -> None:
        self.tree.selection_set(self.tree.get_children())

    def _open_profile(self, _event=None) -> None:
        selection = self.tree.selection()
        if selection:
            webbrowser.open(f"https://www.instagram.com/{selection[0]}/")


class NonFollowersView(UserListView):
    title = "Nicht-Follower"
    subtitle = ("Accounts, denen der ausgewählte Account folgt, die aber nicht zurückfolgen. "
                "Doppelklick öffnet das Profil.")
    filters = ("Alle", "Nicht geschützt", "Geschützt")

    def build_actions(self, bar) -> None:
        bar.grid(row=4, column=0, sticky="ew", pady=(0, 8))
        ctk.CTkButton(bar, text="Alle auswählen", width=130, fg_color=COLORS["card_hover"],
                      hover_color=COLORS["border"], command=self.select_all).pack(
            side="left", padx=(0, 8))
        ctk.CTkButton(bar, text="🛡 Zur Ausnahmeliste", width=160, fg_color=COLORS["card_hover"],
                      hover_color=COLORS["border"], command=self._protect_selected).pack(
            side="left", padx=(0, 8))
        self.unfollow_selected_button = ctk.CTkButton(
            bar, text="Auswahl entfolgen …", width=170, command=self._unfollow_selected)
        self.unfollow_selected_button.pack(side="left", padx=(0, 8))
        self.unfollow_all_button = ctk.CTkButton(
            bar, text="Nicht-Follower entfolgen …", width=220, fg_color=COLORS["danger"],
            hover_color=COLORS["danger_hover"], command=self.app.start_unfollow_all)
        self.unfollow_all_button.pack(side="left")

    def load_items(self, filter_name: str) -> list[str]:
        account_id = self.app.account_id
        if not account_id:
            return []
        items = self.app.follower_manager.get_comparison(account_id).not_following_back
        if filter_name == "Nicht geschützt":
            return [u for u in items if u not in self._whitelist]
        if filter_name == "Geschützt":
            return [u for u in items if u in self._whitelist]
        return items

    def refresh_state(self) -> None:
        state = "normal" if (self.app.busy is False and self.app.account_id) else "disabled"
        self.unfollow_selected_button.configure(state=state)
        self.unfollow_all_button.configure(state=state)

    def _protect_selected(self) -> None:
        selected = self.selected_usernames()
        if not selected:
            messagebox.showinfo("Ausnahmeliste", "Bitte wähle zuerst Accounts aus.")
            return
        self.app.whitelist.add(" ".join(selected))
        self.app.refresh_data()
        self.app.set_status(f"{len(selected)} Account(s) zur Ausnahmeliste hinzugefügt.")

    def _unfollow_selected(self) -> None:
        selected = self.selected_usernames()
        if not selected:
            messagebox.showinfo("Entfolgen", "Bitte wähle zuerst Accounts aus der Liste aus.")
            return
        self.app.start_unfollow(selected)


class FollowersView(UserListView):
    title = "Follower"
    subtitle = "Alle Accounts, die dem ausgewählten Account folgen."
    filters = ("Alle", "Gegenseitig", "Ich folge nicht zurück")

    def load_items(self, filter_name: str) -> list[str]:
        account_id = self.app.account_id
        if not account_id:
            return []
        comparison = self.app.follower_manager.get_comparison(account_id)
        if filter_name == "Gegenseitig":
            return comparison.mutual
        if filter_name == "Ich folge nicht zurück":
            return comparison.fans
        return sorted(self._followers)


class FollowingView(UserListView):
    title = "Following"
    subtitle = "Alle Accounts, denen der ausgewählte Account folgt."
    filters = ("Alle", "Gegenseitig", "Folgen nicht zurück")

    def load_items(self, filter_name: str) -> list[str]:
        account_id = self.app.account_id
        if not account_id:
            return []
        comparison = self.app.follower_manager.get_comparison(account_id)
        if filter_name == "Gegenseitig":
            return comparison.mutual
        if filter_name == "Folgen nicht zurück":
            return comparison.not_following_back
        return sorted(self._following)

"""Ausnahmeliste: Accounts, die bei keinem Account automatisch entfolgt werden."""
from __future__ import annotations

from tkinter import messagebox, ttk

import customtkinter as ctk

from gui.base import BaseView
from gui.theme import COLORS, font


class WhitelistView(BaseView):
    def __init__(self, master, app):
        super().__init__(master, app)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(4, weight=1)

        ctk.CTkLabel(self, text="Ausnahmeliste", font=font(26, True)).grid(
            row=0, column=0, sticky="w")
        ctk.CTkLabel(
            self, text="Diese Accounts werden bei keinem deiner Accounts automatisch entfolgt. "
                       "Die Liste gilt global und wird lokal gespeichert "
                       "(Datenbank + data/whitelist.json).",
            font=font(13), text_color=COLORS["muted"], wraplength=920, justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(0, 12))

        add_row = ctk.CTkFrame(self, fg_color="transparent")
        add_row.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        self.add_var = ctk.StringVar()
        entry = ctk.CTkEntry(add_row, textvariable=self.add_var, width=420,
                             placeholder_text="Benutzername(n) – mehrere mit Komma oder Leerzeichen trennen")
        entry.pack(side="left", padx=(0, 10))
        entry.bind("<Return>", lambda _e: self._add())
        ctk.CTkButton(add_row, text="Hinzufügen", width=120, command=self._add).pack(side="left")
        self.feedback = ctk.CTkLabel(add_row, text="", text_color=COLORS["muted"])
        self.feedback.pack(side="left", padx=14)

        tools = ctk.CTkFrame(self, fg_color="transparent")
        tools.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        self.search_var = ctk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._fill())
        ctk.CTkEntry(tools, textvariable=self.search_var, placeholder_text="Suchen …",
                     width=240).pack(side="left", padx=(0, 10))
        ctk.CTkButton(tools, text="Auswahl entfernen", width=160, fg_color=COLORS["card_hover"],
                      hover_color=COLORS["border"], command=self._remove).pack(side="left")
        self.count_label = ctk.CTkLabel(tools, text="", text_color=COLORS["muted"])
        self.count_label.pack(side="right")

        table = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=12)
        table.grid(row=4, column=0, sticky="nsew")
        self.tree = ttk.Treeview(table, columns=("user",), show="headings",
                                 style="Dark.Treeview", selectmode="extended")
        self.tree.heading("user", text="Geschützte Benutzernamen")
        self.tree.column("user", width=400)
        scrollbar = ctk.CTkScrollbar(table, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y", padx=(0, 4), pady=8)
        self.tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)

    def refresh_data(self) -> None:
        self._fill()

    def _fill(self) -> None:
        query = self.search_var.get().strip().lower().lstrip("@")
        names = self.app.whitelist.all()
        visible = [n for n in names if query in n] if query else names
        self.tree.delete(*self.tree.get_children())
        for name in visible:
            self.tree.insert("", "end", iid=name, values=(f"@{name}",))
        self.count_label.configure(text=f"{len(visible)} von {len(names)} angezeigt")

    def _add(self) -> None:
        text = self.add_var.get()
        if not text.strip():
            return
        added, existing, invalid = self.app.whitelist.add(text)
        parts = []
        if added:
            parts.append(f"{len(added)} hinzugefügt")
        if existing:
            parts.append(f"{len(existing)} bereits vorhanden")
        if invalid:
            parts.append(f"ungültig: {', '.join(invalid[:5])}")
        self.feedback.configure(text=" · ".join(parts),
                                text_color=COLORS["warning"] if invalid else COLORS["success"])
        if not invalid:
            self.add_var.set("")
        self.app.refresh_data()

    def _remove(self) -> None:
        selected = list(self.tree.selection())
        if not selected:
            messagebox.showinfo("Ausnahmeliste", "Bitte wähle zuerst Einträge aus.")
            return
        if not messagebox.askyesno(
                "Entfernen", f"{len(selected)} Account(s) aus der Ausnahmeliste entfernen?\n"
                             "Sie können danach wieder automatisch entfolgt werden."):
            return
        self.app.whitelist.remove(selected)
        self.feedback.configure(text=f"{len(selected)} entfernt", text_color=COLORS["muted"])
        self.app.refresh_data()

"""Account-Seitenleiste: Liste, Auswahl, Anlegen, Umbenennen, Entfernen und Öffnen."""
from __future__ import annotations

import customtkinter as ctk

from core.accounts import account_label
from core.utils import normalize_username
from gui.theme import COLORS, font


class RenameAccountDialog(ctk.CTkToplevel):
    def __init__(self, master, account: dict):
        super().__init__(master)
        self.result: str | None = None
        self.title("Account umbenennen")
        self.geometry("430x240")
        self.minsize(400, 220)
        self.configure(fg_color=COLORS["bg"])
        self.transient(master)

        ctk.CTkLabel(self, text="Instagram-Benutzername", font=font(17, True)).pack(
            anchor="w", padx=22, pady=(20, 4))
        ctk.CTkLabel(
            self, text="Ohne @. Der Name wird für Sync und Profil-Links verwendet.",
            font=font(12), text_color=COLORS["muted"], wraplength=380, justify="left",
        ).pack(anchor="w", padx=22, pady=(0, 10))

        self.entry = ctk.CTkEntry(self, width=380, placeholder_text="username")
        self.entry.pack(anchor="w", padx=22)
        self.entry.insert(0, account.get("username") or "")
        self.entry.bind("<Return>", lambda _event: self._save())

        self.error = ctk.CTkLabel(self, text="", text_color=COLORS["danger"], font=font(12))
        self.error.pack(anchor="w", padx=22, pady=(4, 0))

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.pack(fill="x", padx=22, pady=(10, 16), side="bottom")
        ctk.CTkButton(buttons, text="Abbrechen", fg_color=COLORS["card_hover"],
                      hover_color=COLORS["border"], command=self.destroy).pack(side="left")
        ctk.CTkButton(buttons, text="Speichern", command=self._save).pack(side="right")

        self.after(200, self._grab)

    def _grab(self) -> None:
        try:
            self.lift()
            self.focus_force()
            self.grab_set()
            self.entry.focus_set()
        except Exception:
            pass

    def _save(self) -> None:
        name = normalize_username(self.entry.get())
        if not name:
            self.error.configure(text="Bitte einen gültigen Instagram-Benutzernamen eingeben.")
            return
        self.result = name
        self.destroy()


class AccountsPanel(ctk.CTkFrame):
    """Account-Liste und Aktionen in der linken Sidebar."""

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x")
        ctk.CTkLabel(header, text="ACCOUNTS", font=font(11, True),
                     text_color=COLORS["muted"]).pack(side="left")
        self.count_label = ctk.CTkLabel(header, text="", font=font(11),
                                        text_color=COLORS["muted"])
        self.count_label.pack(side="right")

        self.list_frame = ctk.CTkScrollableFrame(
            self, fg_color=COLORS["card"], corner_radius=10, height=160)
        self.list_frame.pack(fill="x", pady=(6, 8))

        self.add_button = ctk.CTkButton(self, text="+ Account hinzufügen", height=36,
                                        fg_color=COLORS["accent"],
                                        hover_color=COLORS["accent_hover"],
                                        command=lambda: self.app.add_account())
        self.add_button.pack(fill="x", pady=(0, 4))

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", pady=2)
        row.grid_columnconfigure((0, 1), weight=1)
        self.rename_button = ctk.CTkButton(
            row, text="Umbenennen", height=30, fg_color=COLORS["card_hover"],
            hover_color=COLORS["border"], command=self._rename)
        self.rename_button.grid(row=0, column=0, sticky="ew", padx=(0, 2))
        self.delete_button = ctk.CTkButton(
            row, text="Entfernen", height=30, fg_color=COLORS["card_hover"],
            hover_color=COLORS["danger"], command=self._delete)
        self.delete_button.grid(row=0, column=1, sticky="ew", padx=(2, 0))

        self.open_button = ctk.CTkButton(
            self, text="Konto öffnen / anmelden", height=34,
            command=lambda: self.app.open_account())
        self.open_button.pack(fill="x", pady=(4, 0))

    # ------------------------------------------------------------------ Anzeige
    def refresh(self) -> None:
        for child in list(self.list_frame.winfo_children()):
            child.destroy()
        accounts = self.app.account_manager.list()
        self.count_label.configure(text=str(len(accounts)))
        button_state = "disabled" if self.app.busy else "normal"
        for account in accounts:
            active = account["id"] == self.app.selected_id
            button = ctk.CTkButton(
                self.list_frame,
                text=account_label(account),
                anchor="w",
                height=32,
                corner_radius=7,
                fg_color=COLORS["accent"] if active else "transparent",
                hover_color=COLORS["card_hover"],
                text_color=COLORS["text"],
                font=font(12, active),
                state=button_state,
                command=lambda account_id=account["id"]: self.app.select_account(account_id),
            )
            button.pack(fill="x", padx=2, pady=1)
        if not accounts:
            ctk.CTkLabel(self.list_frame, text="Noch kein Account.",
                         text_color=COLORS["muted"], font=font(12)).pack(pady=12)

        enabled = self.app.selected_id is not None and not self.app.busy
        for button in (self.rename_button, self.delete_button, self.open_button):
            button.configure(state="normal" if enabled else "disabled")
        self.add_button.configure(state="disabled" if self.app.busy else "normal")

    # ------------------------------------------------------------------ Aktionen
    def _rename(self) -> None:
        account = self.app.account
        if account is None:
            return
        dialog = RenameAccountDialog(self, account)
        self.app.wait_window(dialog)
        if dialog.result:
            self.app.rename_account(dialog.result)

    def _delete(self) -> None:
        if self.app.account is None:
            return
        self.app.delete_account()

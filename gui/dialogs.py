"""Modale Dialoge: Entfolgen-Vorschau mit ausdrücklicher Bestätigung, Auswahl der Export-Quelle."""
from __future__ import annotations

from pathlib import Path
from tkinter import filedialog, ttk

import customtkinter as ctk

from core.models import UnfollowPlan
from gui.theme import COLORS, font


class UnfollowPreviewDialog(ctk.CTkToplevel):
    """Zeigt, wer entfolgt würde, und verlangt eine ausdrückliche Bestätigung (Wort eintippen)."""

    CONFIRM_WORD = "ENTFOLGEN"

    def __init__(self, master, plan: UnfollowPlan):
        super().__init__(master)
        self.confirmed = False
        self.title("Entfolgen – Vorschau")
        self.geometry("560x640")
        self.minsize(520, 560)
        self.configure(fg_color=COLORS["bg"])
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        total = len(plan.candidates)
        this_session = min(total, plan.quota)

        ctk.CTkLabel(self, text="Entfolgen – Vorschau", font=font(20, True)).pack(
            anchor="w", padx=22, pady=(20, 4))
        info = (f"{total} Account(s) sind zum Entfolgen vorgesehen.\n"
                f"In dieser Sitzung werden höchstens {this_session} verarbeitet "
                f"(Sicherheitslimits). Der Rest bleibt für später offen.")
        if plan.protected:
            info += f"\n{len(plan.protected)} Account(s) sind durch die Ausnahmeliste geschützt und ausgeschlossen."
        source = "Instagram-Export" if plan.source == "export" else "Browser-Synchronisierung"
        info += f"\nDatenquelle: {source} vom {plan.synced_at.replace('T', ' ')}."
        if plan.source == "export":
            info += ("\nHinweis: Export-Daten können veraltet sein. Jedes Profil wird vor dem "
                     "Entfolgen zusätzlich geprüft.")
        ctk.CTkLabel(self, text=info, justify="left", wraplength=500,
                     text_color=COLORS["muted"], font=font(12)).pack(anchor="w", padx=22, pady=(0, 10))

        frame = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=10)
        frame.pack(fill="both", expand=True, padx=22, pady=(0, 10))
        tree = ttk.Treeview(frame, columns=("nr", "user", "when"), show="headings",
                            style="Dark.Treeview", selectmode="none")
        tree.heading("nr", text="#")
        tree.heading("user", text="Benutzername")
        tree.heading("when", text="Zeitpunkt")
        tree.column("nr", width=50, anchor="e", stretch=False)
        tree.column("user", width=240)
        tree.column("when", width=150)
        scrollbar = ctk.CTkScrollbar(frame, command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y", padx=(0, 4), pady=6)
        tree.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        for number, username in enumerate(plan.candidates, start=1):
            tree.insert("", "end", values=(number, f"@{username}",
                                           "jetzt" if number <= plan.quota else "später"))

        ctk.CTkLabel(self, text=f"Zur Bestätigung „{self.CONFIRM_WORD}“ eingeben:",
                     font=font(12)).pack(anchor="w", padx=22)
        self.entry_var = ctk.StringVar()
        self.entry_var.trace_add("write", lambda *_: self._update_button())
        ctk.CTkEntry(self, textvariable=self.entry_var, width=220).pack(anchor="w", padx=22, pady=(4, 10))

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.pack(fill="x", padx=22, pady=(0, 18))
        ctk.CTkButton(buttons, text="Abbrechen", fg_color=COLORS["card_hover"],
                      hover_color=COLORS["border"], command=self._cancel).pack(side="left")
        self.confirm_button = ctk.CTkButton(
            buttons, text=f"{this_session} Account(s) jetzt entfolgen", state="disabled",
            fg_color=COLORS["danger"], hover_color=COLORS["danger_hover"], command=self._confirm)
        self.confirm_button.pack(side="right")

        self.after(200, self._grab)

    def _grab(self) -> None:
        try:
            self.lift()
            self.focus_force()
            self.grab_set()
        except Exception:
            pass

    def _update_button(self) -> None:
        ok = self.entry_var.get().strip().upper() == self.CONFIRM_WORD
        self.confirm_button.configure(state="normal" if ok else "disabled")

    def _confirm(self) -> None:
        self.confirmed = True
        self.destroy()

    def _cancel(self) -> None:
        self.confirmed = False
        self.destroy()


class ExportSourceDialog(ctk.CTkToplevel):
    """Fragt, ob eine ZIP-Datei oder ein entpackter Ordner des Instagram-Exports importiert wird."""

    def __init__(self, master):
        super().__init__(master)
        self.path: Path | None = None
        self.title("Instagram-Export importieren")
        self.geometry("460x260")
        self.configure(fg_color=COLORS["bg"])
        self.transient(master)
        ctk.CTkLabel(
            self, justify="left", wraplength=410, font=font(12), text_color=COLORS["muted"],
            text=("Wähle den heruntergeladenen Instagram-Export (Format: JSON, Bereich "
                  "„Follower und Gefolgte“) als ZIP-Datei oder als entpackten Ordner."),
        ).pack(anchor="w", padx=24, pady=(24, 14))
        ctk.CTkButton(self, text="ZIP-Datei wählen …", command=self._pick_zip).pack(
            fill="x", padx=24, pady=4)
        ctk.CTkButton(self, text="Entpackten Ordner wählen …", command=self._pick_folder).pack(
            fill="x", padx=24, pady=4)
        ctk.CTkButton(self, text="Abbrechen", fg_color=COLORS["card_hover"],
                      hover_color=COLORS["border"], command=self.destroy).pack(
            fill="x", padx=24, pady=(14, 4))
        self.after(200, self._grab)

    def _grab(self) -> None:
        try:
            self.lift()
            self.focus_force()
            self.grab_set()
        except Exception:
            pass

    def _pick_zip(self) -> None:
        selected = filedialog.askopenfilename(
            parent=self, title="Instagram-Export (ZIP)",
            filetypes=[("ZIP-Archiv", "*.zip"), ("Alle Dateien", "*.*")])
        if selected:
            self.path = Path(selected)
            self.destroy()

    def _pick_folder(self) -> None:
        selected = filedialog.askdirectory(parent=self, title="Entpackter Instagram-Export")
        if selected:
            self.path = Path(selected)
            self.destroy()

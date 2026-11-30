"""Gemeinsame Basisklasse aller Ansichten."""
from __future__ import annotations

import customtkinter as ctk


class BaseView(ctk.CTkFrame):
    """Eine Ansicht im Hauptbereich. `app` ist das Hauptfenster (Zugriff auf Dienste und Zustand)."""

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app

    def refresh_data(self) -> None:
        """Lädt Daten neu (nach Sync, Import, Entfolgen, Whitelist-Änderung)."""

    def refresh_state(self) -> None:
        """Aktualisiert Schaltflächen/Anzeigen (Verbindungs- und Busy-Status)."""

    def on_show(self) -> None:
        """Wird aufgerufen, wenn die Ansicht sichtbar wird (z. B. für teure Prüfungen)."""

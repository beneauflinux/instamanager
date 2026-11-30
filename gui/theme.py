"""Farben, Schriften und Treeview-Stil für das dunkle Design."""
from __future__ import annotations

from tkinter import ttk

import customtkinter as ctk

COLORS = {
    "bg": "#0e1014",
    "sidebar": "#13161c",
    "card": "#1a1e27",
    "card_hover": "#232836",
    "border": "#2a3040",
    "text": "#e8eaf0",
    "muted": "#8d95a8",
    "accent": "#7c5cff",
    "accent_hover": "#6a49f0",
    "success": "#34d399",
    "warning": "#fbbf24",
    "danger": "#ef4444",
    "danger_hover": "#dc2626",
}


def font(size: int = 13, bold: bool = False) -> ctk.CTkFont:
    return ctk.CTkFont(size=size, weight="bold" if bold else "normal")


def apply_treeview_style() -> None:
    """Dunkler Stil für ttk.Treeview (verarbeitet auch mehrere Tausend Zeilen flüssig)."""
    style = ttk.Style()
    style.theme_use("default")
    style.configure("Dark.Treeview",
                    background=COLORS["card"], fieldbackground=COLORS["card"],
                    foreground=COLORS["text"], rowheight=28, borderwidth=0,
                    font=("Segoe UI", 11))
    style.configure("Dark.Treeview.Heading",
                    background=COLORS["sidebar"], foreground=COLORS["text"],
                    relief="flat", font=("Segoe UI", 11, "bold"))
    style.map("Dark.Treeview",
              background=[("selected", COLORS["accent"])],
              foreground=[("selected", "#ffffff")])
    style.map("Dark.Treeview.Heading", background=[("active", COLORS["card_hover"])])

"""Kleine, abhängigkeitsfreie Hilfsfunktionen."""
from __future__ import annotations

import re
from datetime import datetime

_USERNAME_RE = re.compile(r"^[a-z0-9._]{1,30}$")
_URL_RE = re.compile(r"instagram\.com/(?:_u/)?([a-z0-9._]+)")
_SPLIT_RE = re.compile(r"[\s,;]+")
_COUNT_RE = re.compile(r"(\d+(?:[.,\s]\d+)*)(?:\s*(mio|mrd|tsd|k|m|b)(?![a-zäöü]))?")
_SUFFIX = {
    "k": 1_000, "tsd": 1_000,
    "m": 1_000_000, "mio": 1_000_000,
    "b": 1_000_000_000, "mrd": 1_000_000_000,
}


def normalize_username(raw) -> str | None:
    """Normalisiert einen Instagram-Benutzernamen (klein, ohne @ / URL).

    Gibt None zurück, wenn das Ergebnis kein gültiger Benutzername ist.
    """
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if not text:
        return None
    match = _URL_RE.search(text)
    if match:
        text = match.group(1)
    text = text.lstrip("@").strip("/ ")
    return text if _USERNAME_RE.match(text) else None


def split_usernames(text: str) -> tuple[list[str], list[str]]:
    """Zerlegt eine Eingabe (Komma/Leerzeichen/Zeilenumbruch) in gültige und ungültige Namen."""
    valid: list[str] = []
    invalid: list[str] = []
    seen: set[str] = set()
    for token in _SPLIT_RE.split(text or ""):
        if not token:
            continue
        name = normalize_username(token)
        if name is None:
            invalid.append(token)
        elif name not in seen:
            seen.add(name)
            valid.append(name)
    return valid, invalid


def unique_in_order(items) -> list[str]:
    """Entfernt Duplikate, behält die Reihenfolge."""
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def parse_count(text: str | None) -> int | None:
    """Liest Zahlen wie '1,234', '12.345 Follower', '1.2M' oder '1,5 Mio.' ein."""
    if not text:
        return None
    cleaned = text.lower().replace("\u202f", " ").replace("\xa0", " ").strip()
    match = _COUNT_RE.search(cleaned)
    if not match:
        return None
    number, suffix = match.group(1), match.group(2)
    if suffix:
        try:
            value = float(number.replace(" ", "").replace(",", "."))
        except ValueError:
            return None
        return int(round(value * _SUFFIX[suffix]))
    digits = re.sub(r"[.,\s]", "", number)
    return int(digits) if digits else None


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def sync_notice_text(sync: dict | None, last_complete: dict | None) -> str | None:
    """Dauerhafter Hinweis für die Listenansichten bei unvollständigem Sync."""
    if sync is None or sync.get("complete"):
        return None
    attempt = str(sync.get("created_at") or "").replace("T", " ")
    if last_complete is not None and last_complete.get("created_at"):
        retained = ("Letzter vollständiger Sync: "
                    f"{str(last_complete['created_at']).replace('T', ' ')}. "
                    "Die Listen bleiben erhalten.")
    else:
        retained = ("Es gibt noch keinen vollständigen Sync. Vorhandene Listen bleiben "
                    "unverändert.")
    return (f"Letzter Sync-Versuch: {attempt} – unvollständig. {retained} "
            "Entfolgen ist gesperrt.")

"""Liest den offiziellen Instagram-Datenexport ("Deine Informationen herunterladen").

Unterstützt:
  * ZIP-Datei oder entpackten Ordner (Dateien werden rekursiv gesucht)
  * JSON-Format  (followers_1.json, following.json)
  * HTML-Format  (followers_1.html, following.html)
"""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path, PurePosixPath
from typing import Iterator

from core.errors import ExportFormatError
from core.models import ExportData
from core.utils import normalize_username, unique_in_order

_FOLLOWERS_RE = re.compile(r"^followers(_\d+)?\.(json|html)$", re.IGNORECASE)
_FOLLOWING_RE = re.compile(r"^following(_\d+)?\.(json|html)$", re.IGNORECASE)
_HTML_LINK_RE = re.compile(
    r"href=\"https?://(?:www\.)?instagram\.com/(?:_u/)?([A-Za-z0-9._]+)/?\"", re.IGNORECASE)
_MAX_FILE_BYTES = 300 * 1024 * 1024  # Schutz vor manipulierten/riesigen ZIP-Einträgen


def _iter_candidate_files(path: Path) -> Iterator[tuple[str, bytes]]:
    """Liefert (Dateiname, Inhalt) für alle relevanten Dateien."""
    if path.is_dir():
        for file in sorted(path.rglob("*")):
            if file.is_file() and (_FOLLOWERS_RE.match(file.name) or _FOLLOWING_RE.match(file.name)):
                yield str(file), file.read_bytes()
    elif path.is_file() and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                name = PurePosixPath(info.filename).name
                if info.is_dir() or not (_FOLLOWERS_RE.match(name) or _FOLLOWING_RE.match(name)):
                    continue
                if info.file_size > _MAX_FILE_BYTES:
                    continue
                yield info.filename, archive.read(info)
    elif path.is_file():
        if _FOLLOWERS_RE.match(path.name) or _FOLLOWING_RE.match(path.name):
            yield str(path), path.read_bytes()
    else:
        raise ExportFormatError(f"Pfad nicht gefunden: {path}")


def _names_from_json(data) -> list[str]:
    entries = data
    if isinstance(data, dict):
        # z. B. {"relationships_following": [...]} oder {"relationships_followers": [...]}
        entries = []
        for value in data.values():
            if isinstance(value, list):
                entries.extend(value)
    names: list[str] = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        found = False
        for item in entry.get("string_list_data") or []:
            if not isinstance(item, dict):
                continue
            name = normalize_username(item.get("value")) or normalize_username(item.get("href"))
            if name:
                names.append(name)
                found = True
        if not found:
            name = normalize_username(entry.get("title"))
            if name:
                names.append(name)
    return names


def _names_from_html(text: str) -> list[str]:
    names = []
    for match in _HTML_LINK_RE.finditer(text):
        name = normalize_username(match.group(1))
        if name:
            names.append(name)
    return names


def _parse_file(filename: str, content: bytes) -> list[str]:
    if filename.lower().endswith(".json"):
        try:
            return _names_from_json(json.loads(content.decode("utf-8")))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ExportFormatError(f"Datei {Path(filename).name} ist kein gültiges JSON.") from exc
    return _names_from_html(content.decode("utf-8", errors="replace"))


def parse_export(path: str | Path) -> ExportData:
    """Liest Follower und Following aus einem Instagram-Export."""
    source = Path(path)
    followers: list[str] = []
    following: list[str] = []
    followers_found = following_found = False
    used: list[str] = []

    for filename, content in _iter_candidate_files(source):
        base = PurePosixPath(filename.replace("\\", "/")).name
        names = _parse_file(base, content)
        if _FOLLOWERS_RE.match(base):
            followers.extend(names)
            followers_found = True
        elif _FOLLOWING_RE.match(base):
            following.extend(names)
            following_found = True
        used.append(filename)

    if not followers_found or not following_found:
        raise ExportFormatError(
            "Im Export wurden nicht beide Dateien gefunden (followers_1.json und following.json). "
            "Bitte beim Export 'Follower und Gefolgte' im JSON-Format auswählen."
        )
    return ExportData(unique_in_order(followers), unique_in_order(following), used)

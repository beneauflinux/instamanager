"""Lokale Selbsttests für Umgebung, Datenbank, Ordner und offene Browser-Sessions.

Die Prüfungen sind rein lesend (bis auf eine kurze Schreibprobe in den App-Ordnern)
und liefern verständliche Hinweise statt Ausnahmen. Der Instagram-Oberflächentest
liegt in `browser.instagram_browser` und wird nur auf ausdrücklichen Wunsch gestartet.
"""
from __future__ import annotations

import importlib.metadata
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from core.config import DATA_DIR, LOG_DIR, PROFILES_DIR

OK = "ok"
WARNING = "warning"
ERROR = "error"
INFO = "info"

REQUIRED_TABLES = {
    "accounts", "settings", "whitelist", "relationships", "comparison_results",
    "sync_history", "action_log", "relationship_events",
}

# Bis zu dieser vom Zähler gemeldeten Größe liest der Oberflächentest die ganze Liste
# (inklusive Nachladen), damit er die Anzahl sicher mit dem Zähler vergleichen kann.
SMALL_LIST_LIMIT = 60


@dataclass(frozen=True)
class DiagnosticCheck:
    """Ein einzelnes Prüfergebnis mit optionalem Hinweis für den Benutzer."""

    area: str
    name: str
    status: str          # "ok" | "warning" | "error" | "info"
    detail: str
    hint: str = ""


def list_count_check(area: str, label: str, raw_count: int, unique_count: int,
                     expected: int | None) -> DiagnosticCheck:
    """Vergleicht die im Dialog erkannten Namen mit dem Zähler.

    `raw_count` zählt alle Link-Treffer (Instagram verlinkt Avatar und Username doppelt),
    `unique_count` die eindeutigen, gefilterten Benutzernamen.
    """
    detail = f"Liste geöffnet: {unique_count} eindeutige Namen"
    if raw_count > unique_count:
        detail += f" ({raw_count} Link-Treffer)"
    if expected is None:
        detail += " – Zähler nicht exakt lesbar."
        if not unique_count:
            return DiagnosticCheck(area, label, WARNING, detail,
                                   "Die Liste scheint leer zu sein. Bitte den Account im Browser "
                                   "prüfen und den Test wiederholen.")
        return DiagnosticCheck(area, label, OK, detail)

    detail += f" – Zähler: {expected}."
    if unique_count > expected:
        return DiagnosticCheck(
            area, label, WARNING, detail,
            "Die Liste enthält mehr Namen als der Zähler – meist ein gelöschtes/deaktiviertes "
            "Profil, das Instagram noch in der Liste führt, oder ein kurz nachhinkender Zähler. "
            "Bitte das Sync-Ergebnis prüfen und ggf. den Instagram-Export importieren.")
    if unique_count < expected:
        if expected <= SMALL_LIST_LIMIT:
            return DiagnosticCheck(
                area, label, WARNING, detail,
                "Es fehlen Namen gegenüber dem Zähler – evtl. ein Eintrag ohne Profil-Link, "
                "noch nicht geladen oder die Oberfläche hat sich geändert. Bitte den "
                "Instagram-Export importieren und die Synchronisierung prüfen.")
        detail += " (sichtbarer Anfang der Liste)"
        detail += " Die Vollständigkeit prüft die Synchronisierung."
    return DiagnosticCheck(area, label, OK, detail)


def _version(package: str) -> str | None:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def _human_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size} Byte"


def _python_checks() -> list[DiagnosticCheck]:
    version = sys.version.split()[0]
    if sys.version_info >= (3, 10):
        return [DiagnosticCheck("System", "Python", OK, f"{version} ({sys.executable})")]
    return [DiagnosticCheck("System", "Python", ERROR, f"{version} ist zu alt",
                            "Bitte Python 3.10 oder neuer installieren.")]


def _playwright_checks(check_browser: bool) -> list[DiagnosticCheck]:
    version = _version("playwright")
    try:
        import playwright  # noqa: F401
    except ImportError:
        return [DiagnosticCheck("System", "Playwright", ERROR, "Nicht installiert",
                                "Bitte ausführen: pip install -r requirements.txt")]
    checks = [DiagnosticCheck("System", "Playwright", OK, f"Version {version or 'unbekannt'}")]
    if not check_browser:
        return checks
    try:
        from playwright.sync_api import sync_playwright

        started = time.monotonic()
        with sync_playwright() as pw:
            executable = pw.chromium.executable_path
            if not executable or not Path(executable).exists():
                checks.append(DiagnosticCheck(
                    "System", "Chromium", ERROR, "Browser-Datei nicht gefunden",
                    "Bitte ausführen: playwright install chromium"))
                return checks
            browser = pw.chromium.launch(headless=True)
            browser.close()
        duration = time.monotonic() - started
        checks.append(DiagnosticCheck(
            "System", "Chromium", OK,
            f"Startet in {duration:.1f} s ({Path(executable).name})"))
    except Exception as exc:  # noqa: BLE001 - Diagnose darf nie selbst abstürzen
        message = str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__
        checks.append(DiagnosticCheck("System", "Chromium", ERROR,
                                      f"Start fehlgeschlagen: {message}",
                                      "Bitte ausführen: playwright install chromium"))
    return checks


def _database_checks(db) -> list[DiagnosticCheck]:
    checks: list[DiagnosticCheck] = []
    try:
        integrity = str(db.integrity_check())
    except Exception as exc:  # noqa: BLE001
        checks.append(DiagnosticCheck("Datenbank", "Integrität", ERROR,
                                      f"Prüfung fehlgeschlagen: {exc}",
                                      "Bitte ein Backup der Datenbank anlegen und die App neu starten."))
    else:
        healthy = integrity.strip().lower() == "ok"
        checks.append(DiagnosticCheck(
            "Datenbank", "Integrität", OK if healthy else ERROR,
            "SQLite meldet keinen Schaden." if healthy else integrity.splitlines()[0][:200],
            "" if healthy else "Bitte ein Backup anlegen; bei anhaltendem Fehler die Datenbank ersetzen."))

    try:
        missing = REQUIRED_TABLES - db.table_names()
    except Exception as exc:  # noqa: BLE001
        checks.append(DiagnosticCheck("Datenbank", "Schema", ERROR,
                                      f"Tabellen nicht lesbar: {exc}"))
    else:
        checks.append(DiagnosticCheck(
            "Datenbank", "Schema", OK if not missing else ERROR,
            "Alle Tabellen vorhanden." if not missing
            else f"Fehlende Tabellen: {', '.join(sorted(missing))}",
            "" if not missing else "Die App einmal neu starten; die Tabellen werden automatisch angelegt."))

    try:
        path = Path(db.path)
        size = path.stat().st_size if path.exists() else 0
        checks.append(DiagnosticCheck("Datenbank", "Datei", OK if path.exists() else ERROR,
                                      f"{path} ({_human_size(size)})"))
        stats = db.stats()
    except Exception as exc:  # noqa: BLE001
        checks.append(DiagnosticCheck("Datenbank", "Inhalt", ERROR, f"Nicht lesbar: {exc}"))
        return checks

    checks.append(DiagnosticCheck(
        "Datenbank", "Inhalt", INFO,
        f"{stats['accounts']} Accounts · {stats['relationships']} Beziehungen · "
        f"{stats['syncs']} Synchronisierungen · {stats['actions']} Aktionen · "
        f"{stats['events']} Verlaufs-Ereignisse"))
    if stats["accounts"] == 0:
        checks.append(DiagnosticCheck("Datenbank", "Accounts", WARNING,
                                      "Noch keine Accounts angelegt.",
                                      "Lege links einen Account an und melde dich im Browser an."))
    elif stats["usernames"] < stats["accounts"]:
        missing = stats["accounts"] - stats["usernames"]
        checks.append(DiagnosticCheck(
            "Datenbank", "Accounts", WARNING,
            f"{missing} von {stats['accounts']} Accounts ohne Instagram-Username.",
            "Account öffnen und anmelden oder über „Umbenennen“ einen Namen setzen."))
    else:
        checks.append(DiagnosticCheck("Datenbank", "Accounts", OK,
                                      f"{stats['accounts']} Accounts mit Username."))
    return checks


def _path_checks(data_dir: Path, profiles_dir: Path, logs_dir: Path) -> list[DiagnosticCheck]:
    checks: list[DiagnosticCheck] = []
    for label, path in (("Datenordner", data_dir), ("Profilordner", profiles_dir),
                        ("Logordner", logs_dir)):
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".diagnose_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            checks.append(DiagnosticCheck("Dateien", label, ERROR,
                                          f"Nicht beschreibbar: {exc}",
                                          "Bitte Schreibrechte für den Programmordner prüfen."))
        else:
            checks.append(DiagnosticCheck("Dateien", label, OK, f"{path} (beschreibbar)"))
    try:
        profiles = [p for p in profiles_dir.iterdir() if p.is_dir()]
    except OSError:
        profiles = []
    checks.append(DiagnosticCheck("Dateien", "Browser-Profile", INFO,
                                  f"{len(profiles)} gespeicherte Browser-Profile."))
    return checks


def _session_checks(db, sessions: dict[str, str]) -> list[DiagnosticCheck]:
    try:
        accounts = {account["id"]: account for account in db.list_accounts()}
        order = {account["id"]: index for index, account in enumerate(db.list_accounts())}
    except Exception as exc:  # noqa: BLE001
        return [DiagnosticCheck("Sessions", "Sessions", ERROR, f"Nicht lesbar: {exc}")]

    open_items = [(account_id, status) for account_id, status in sessions.items()
                  if status != "closed"]
    if not open_items:
        return [DiagnosticCheck(
            "Sessions", "Offene Sessions", INFO, "Keine Browser-Sessions geöffnet.",
            "Öffne einen Account, um Anmeldung und Instagram-Oberfläche live zu prüfen.")]

    checks: list[DiagnosticCheck] = []
    for account_id, status in sorted(open_items, key=lambda item: order.get(item[0], 999)):
        account = accounts.get(account_id)
        name = (f"@{account['username']}" if account and account.get("username")
                else (account or {}).get("display_name") or account_id)
        if status == "logged_in":
            checks.append(DiagnosticCheck("Sessions", name, OK,
                                          "Browser offen, Session-Cookie vorhanden."))
        else:
            checks.append(DiagnosticCheck(
                "Sessions", name, WARNING, "Browser offen, aber nicht angemeldet.",
                "Im Browserfenster anmelden; danach die Prüfung erneut starten."))
    return checks


def run_local_checks(db, sessions: dict[str, str], check_browser: bool = True,
                     data_dir: str | Path = DATA_DIR,
                     profiles_dir: str | Path = PROFILES_DIR,
                     logs_dir: str | Path = LOG_DIR) -> list[DiagnosticCheck]:
    """Führt alle lokalen Prüfungen aus.

    `check_browser=True` startet Chromium kurz unsichtbar, um die Installation zu testen
    (dauert etwa ein bis zwei Sekunden). Bei `False` wird nur das Playwright-Paket geprüft.
    """
    checks = _python_checks()
    checks += _playwright_checks(check_browser)
    checks += _database_checks(db)
    checks += _path_checks(Path(data_dir), Path(profiles_dir), Path(logs_dir))
    checks += _session_checks(db, sessions)
    return checks

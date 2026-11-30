"""Browser-Anbindung: sichtbares Chromium via Playwright (sync API).

Jeder Account besitzt ein eigenes, persistentes Chromium-Profil unter `profiles/<id>/`.
Die Sitzung bleibt dadurch über Neustarts erhalten. Beim ersten Öffnen können die
Sessions aus den alten Qt-Profilen übernommen werden (siehe core.legacy_migration).

WICHTIG: Playwrights Sync-API ist an den Thread gebunden, in dem sie gestartet wurde.
Alle Methoden dieser Klasse müssen daher im selben Thread laufen – das übernimmt
`browser.worker.BrowserWorker`.

Es werden bewusst KEINE Zugangsdaten gespeichert. Sicherheitsabfragen, CAPTCHAs und
Warnungen werden niemals umgangen – bei jedem Hinweis darauf wird der Vorgang gestoppt.
"""
from __future__ import annotations

import functools
import logging
import random
import re
import time
from pathlib import Path
from threading import Event
from typing import Callable

from core.config import INSTAGRAM_URL
from core.diagnostics import (SMALL_LIST_LIMIT, DiagnosticCheck, ERROR, OK, WARNING,
                              list_count_check)
from core.errors import (AccountNotFoundError, AppError, BrowserClosedError, ConfigurationError,
                         ConnectionLostError, NotLoggedInError, OperationCancelled,
                         OwnProfileMismatchError, PageLoadError, SecurityCheckError)
from core.models import CollectionResult, UnfollowOutcome
from core.utils import normalize_username, parse_count

try:  # Playwright ist optional importierbar, damit Export-Import auch ohne Playwright funktioniert.
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:  # pragma: no cover
    PLAYWRIGHT_AVAILABLE = False

    class PlaywrightError(Exception):  # type: ignore[no-redef]
        pass

    class PlaywrightTimeout(PlaywrightError):  # type: ignore[no-redef]
        pass

log = logging.getLogger(__name__)

ProgressFn = Callable[..., None]

# Pfadsegmente, die auf Instagram keine Benutzerprofile sind.
RESERVED_PATHS = {
    "explore", "accounts", "reels", "reel", "direct", "stories", "p", "tv", "about", "legal",
    "developer", "directory", "web", "challenge", "emails", "privacy", "session", "oauth", "api",
    "nametag", "ar", "tags", "locations", "settings", "notifications", "create", "threads",
}

# Mehrwort-Phrasen (klein geschrieben), die auf Warnungen/Sicherheitsprüfungen hindeuten.
BLOCK_PHRASES = (
    "try again later", "action blocked", "we restrict certain activity", "confirm it's you",
    "confirm that it's you", "unusual activity", "suspicious activity", "automated behavior",
    "i'm not a robot", "temporarily blocked", "temporarily locked", "has been suspended",
    "has been disabled", "security check",
    "versuche es später", "später noch einmal", "aktion blockiert",
    "wir schränken bestimmte aktivitäten ein", "bestätige, dass du es bist",
    "ungewöhnliche aktivität", "verdächtige aktivität", "automatisiertes verhalten",
    "ich bin kein roboter", "vorübergehend gesperrt", "wurde gesperrt", "wurde deaktiviert",
    "sicherheitsüberprüfung",
)
BLOCK_URL_PARTS = ("/challenge", "/accounts/suspended", "/accounts/disabled", "checkpoint")

NOT_FOUND_PHRASES = (
    "this page isn't available", "this page isn’t available", "sorry, this page",
    "the link you followed may be broken", "page not found",
    "diese seite ist leider nicht verfügbar", "leider ist diese seite nicht verfügbar",
    "möglicherweise defekt", "seite nicht gefunden",
)

_FOLLOWING_RE = re.compile(r"^(following|gefolgt|abonniert)$", re.IGNORECASE)
_REQUESTED_RE = re.compile(r"^(requested|angefragt|anfrage gesendet)$", re.IGNORECASE)
_FOLLOW_RE = re.compile(
    r"^(follow|folgen|follow back|ebenfalls folgen|zurückfolgen|zurück folgen)$", re.IGNORECASE)
_FOLLOWS_YOU_RE = re.compile(r"\b(follows you|folgt dir)\b", re.IGNORECASE)
_UNFOLLOW_ITEM_RE = re.compile(
    r"^(unfollow|entfolgen|nicht mehr folgen|abo beenden|abonnement beenden)$", re.IGNORECASE)

MAX_STAGNANT_SCROLLS = 8

_JS_MARK_SCROLLER = """
() => {
  const dialog = document.querySelector("div[role='dialog']");
  if (!dialog) return false;
  document.querySelectorAll('[data-igm-scroll]').forEach(e => e.removeAttribute('data-igm-scroll'));
  let best = null;
  for (const el of dialog.querySelectorAll('*')) {
    const style = getComputedStyle(el);
    if ((style.overflowY === 'auto' || style.overflowY === 'scroll') &&
        el.scrollHeight > el.clientHeight + 5) {
      if (!best || el.scrollHeight > best.scrollHeight) best = el;
    }
  }
  if (!best) return false;
  best.setAttribute('data-igm-scroll', '1');
  return true;
}
"""

_JS_EXTRACT_NAMES = """
(kind) => {
  const dialog = document.querySelector("div[role='dialog']");
  if (!dialog) return null;
  // Nur echte Listenzeilen zählen: Der Dialog enthält oft zusätzlich einen Bereich
  // "Für dich vorgeschlagen" ("Suggested for you") mit weiteren Profil-Links.
  // Echte Zeilen erkennt man am Status-Button: Entfernen (Follower) bzw. Gefolgt/Angefragt.
  const wanted = kind === 'followers'
    ? new Set(['entfernen', 'remove'])
    : new Set(['gefolgt', 'following', 'angefragt', 'requested']);
  const actions = new Set([...wanted, 'folgen', 'follow', 'follow back', 'zurückfolgen',
                           'zurück folgen', 'ebenfalls folgen']);
  const names = [];
  const seen = new Set();
  dialog.querySelectorAll('a[href]').forEach(a => {
    const m = (a.getAttribute('href') || '').match(/^\\/([A-Za-z0-9._]+)\\/$/);
    if (!m) return;
    const name = m[1].toLowerCase();
    if (seen.has(name)) return;
    // Die passende Zeile ist der erste Vorfahr mit einem Status-Button.
    let node = a;
    for (let depth = 0; node && node !== dialog && depth < 14; depth++) {
      let rowFound = false;
      let isWanted = false;
      // Alle Buttons der Zeile prüfen: Follower-Zeilen enthalten oft sowohl "Folgen"
      // (zurückfolgen) als auch "Entfernen". Vorschlagszeilen haben nur "Folgen".
      for (const control of node.querySelectorAll("[role='button'], button")) {
        const text = (control.innerText || '').replace(/\\s+/g, ' ').trim().toLowerCase();
        if (!actions.has(text)) continue;
        rowFound = true;
        if (wanted.has(text)) isWanted = true;
      }
      if (rowFound) {
        if (isWanted) { seen.add(name); names.push(name); }
        return;
      }
      node = node.parentElement;
    }
  });
  return names;
}
"""

_JS_SCROLL_DOWN = """
() => {
  const el = document.querySelector('[data-igm-scroll]');
  if (el) { el.scrollTop = el.scrollHeight; return true; }
  return false;
}
"""

_JS_FIND_STAT = r"""
(args) => {
  document.querySelectorAll('[data-igm-stat]').forEach(e => e.removeAttribute('data-igm-stat'));
  const labels = args.kind === 'followers'
    ? '(?:followers?|abonnenten)'
    : '(?:following|gefolgt|abonniert)';
  const re = new RegExp('^\\d[\\d.,\\s]*(?:k|m|mio\\.?|mrd\\.?|tsd\\.?)?\\s*' + labels + '$', 'i');
  const headers = Array.from(document.querySelectorAll('header'));
  const scopes = headers.length ? headers : [document.body];
  const matches = [];
  for (const root of scopes) {
    for (const el of root.querySelectorAll('*')) {
      const text = (el.innerText || '').replace(/\s+/g, ' ').trim();
      if (text && text.length < 60 && re.test(text)) matches.push(el);
    }
  }
  if (!matches.length) return null;
  // kleinstes passendes Element: keines seiner Kinder passt ebenfalls
  const leaves = matches.filter(el => !matches.some(o => o !== el && el.contains(o)));
  const target = leaves[0];
  target.setAttribute('data-igm-stat', args.kind);
  const withTitle = target.matches('[title]') ? target : target.querySelector('[title]');
  return {
    title: withTitle ? withTitle.getAttribute('title') : null,
    text: (target.innerText || '').replace(/\s+/g, ' ').trim()
  };
}
"""

_JS_WARNING_TEXTS = """
() => Array.from(document.querySelectorAll("[role='dialog'], [role='alert']"))
        .map(e => (e.innerText || '').slice(0, 800))
"""


_JS_DETECT_USERNAME = r"""
() => {
  try {
    const clean = (s) => (s || '').replace(/^\/+|\/+$/g, '');
    const reserved = new Set([
      '', 'accounts', 'about', 'explore', 'direct', 'reels', 'stories',
      'p', 'tv', 'challenge', 'developer', 'legal', 'web', 'emails',
      'privacy', 'terms', 'press', 'api', 'static'
    ]);
    const meta = document.querySelector('meta[property="og:title"]');
    const titleText = (meta && meta.content) || document.title || '';
    const match = titleText.match(/\(@?([A-Za-z0-9._]{1,30})\)/);
    if (match) return {name: match[1], confidence: 'title'};
    const candidates = [];
    for (const a of document.querySelectorAll('a[href]')) {
      try {
        const u = new URL(a.href, location.origin);
        if (u.hostname !== location.hostname) continue;
        const path = clean(u.pathname);
        if (!path || path.includes('/')) continue;
        if (!reserved.has(path.toLowerCase()) && /^[A-Za-z0-9._]{1,30}$/.test(path)) {
          const txt = (a.innerText || a.getAttribute('aria-label') || '').trim();
          candidates.push({name: path, text: txt});
        }
      } catch (_) {}
    }
    const preferred = candidates.find(x => /profile|your profile|profil/i.test(x.text));
    if (preferred) return {name: preferred.name, confidence: 'profile-link'};
    return null;
  } catch (_) { return null; }
}
"""


def _translate_error(exc: Exception) -> AppError:
    """Übersetzt Playwright-Fehler in verständliche Anwendungsfehler."""
    message = str(exc)
    lowered = message.lower()
    if any(s in lowered for s in ("has been closed", "target closed", "browser closed",
                                  "connection closed", "browser has been closed")):
        return BrowserClosedError()
    if "net::err_" in lowered:
        return ConnectionLostError()
    if isinstance(exc, PlaywrightTimeout):
        return PageLoadError("Zeitüberschreitung beim Laden von Instagram.")
    return PageLoadError(f"Browserfehler: {message.splitlines()[0][:200] if message else exc}")


def _guard(func):
    """Wandelt Playwright-Ausnahmen in AppError um."""
    @functools.wraps(func)
    def wrapper(self, *args, **kwargs):
        try:
            return func(self, *args, **kwargs)
        except AppError:
            raise
        except PlaywrightError as exc:
            raise _translate_error(exc) from exc
    return wrapper


class InstagramBrowser:
    """Ein Account = ein persistentes Chromium-Profil."""

    def __init__(self, account_id: str, profile_path: str | Path,
                 locale: str = "de-DE", pw=None) -> None:
        self.account_id = account_id
        self.profile_path = Path(profile_path)
        self.locale = locale
        self._pw = pw
        self._owns_pw = pw is None
        self._context = None
        self._page = None
        self._started = False

    # ------------------------------------------------------------------ Lebenszyklus
    @property
    def was_started(self) -> bool:
        return self._started

    @property
    def context(self):
        """Playwright-BrowserContext – wird für die Cookie-Übernahme benötigt."""
        return self._context

    @_guard
    def start(self, headless: bool = False) -> None:
        """Öffnet ein Chromium-Fenster mit dem persistenten Profil des Accounts.

        `headless=True` wird nur für Tests der Diagnose verwendet.
        """
        if not PLAYWRIGHT_AVAILABLE:
            raise ConfigurationError(
                "Playwright ist nicht installiert. Bitte ausführen: pip install -r requirements.txt")
        if self.is_open():
            self.bring_to_front()
            return
        self.close()
        self.profile_path.mkdir(parents=True, exist_ok=True)
        if self._pw is None:
            self._pw = sync_playwright().start()
            self._owns_pw = True
        try:
            self._context = self._pw.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_path),
                headless=headless,
                locale=self.locale,
                viewport={"width": 1280, "height": 860},
            )
        except PlaywrightError as exc:
            self.close()
            lowered = str(exc).lower()
            if "executable doesn't exist" in lowered or "playwright install" in lowered:
                raise ConfigurationError(
                    "Chromium ist nicht installiert. Bitte ausführen: playwright install chromium") from exc
            raise
        pages = [p for p in self._context.pages if not p.is_closed()]
        self._page = pages[0] if pages else self._context.new_page()
        self._started = True

    @_guard
    def open_home(self) -> None:
        """Öffnet instagram.com. Eine eventuelle Login-Seite ist hier kein Fehler."""
        self._ensure_page()
        if self._page is None:
            raise BrowserClosedError()
        self._page.goto(INSTAGRAM_URL, wait_until="domcontentloaded", timeout=60_000)
        self._wait(1200)

    @_guard
    def navigate(self, url: str) -> None:
        self._ensure_page()
        self._goto(url)

    def bring_to_front(self) -> None:
        try:
            self._ensure_page()
            if self._page is not None and not self._page.is_closed():
                self._page.bring_to_front()
        except Exception:
            pass

    def close(self) -> None:
        try:
            if self._context is not None:
                self._context.close()
        except Exception:
            pass
        if self._owns_pw and self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None
        self._context = self._page = None
        self._started = False

    def is_open(self) -> bool:
        if self._context is None:
            return False
        try:
            self._ensure_page()
            return self._page is not None and not self._page.is_closed()
        except Exception:
            return False

    def _ensure_page(self) -> None:
        """Falls der Tab geschlossen wurde: vorhandenen Tab verwenden oder neu öffnen."""
        if self._page is not None and not self._page.is_closed():
            return
        pages = [p for p in (self._context.pages if self._context else []) if not p.is_closed()]
        if pages:
            self._page = pages[-1]
        elif self._context is not None:
            try:
                self._page = self._context.new_page()
            except Exception:
                self._page = None
        else:
            self._page = None

    # ------------------------------------------------------------------ Username-Erkennung
    @_guard
    def detect_username(self) -> str | None:
        """Versucht den eingeloggten Username aus der aktuellen Instagram-Seite zu lesen.

        Instagram hat dafür keine stabile API; die Erkennung ist bewusst vorsichtig und
        liefert nur bei einem eindeutigen Titel-/Profil-Link-Treffer einen Namen.
        """
        self._ensure_page()
        if self._page is None or self.session_status() != "logged_in":
            return None
        url = (self._page.url or "").lower()
        if "/accounts/login" in url or "/challenge" in url:
            return None
        data = self._page.evaluate(_JS_DETECT_USERNAME)
        if not isinstance(data, dict):
            return None
        if data.get("confidence") not in ("title", "profile-link"):
            return None
        return normalize_username(data.get("name"))

    # ------------------------------------------------------------------ Anmeldestatus
    def session_status(self) -> str:
        """'closed' | 'logged_out' | 'logged_in' – ohne Seitenaufruf, nur über das Session-Cookie."""
        if not self.is_open():
            return "closed"
        try:
            cookies = self._context.cookies("https://www.instagram.com")
        except Exception:
            return "closed"
        has_session = any(c.get("name") == "sessionid" and c.get("value") for c in cookies)
        return "logged_in" if has_session else "logged_out"

    def ensure_logged_in(self) -> None:
        status = self.session_status()
        if status == "closed":
            raise BrowserClosedError()
        if status == "logged_out":
            raise NotLoggedInError()

    # ------------------------------------------------------------------ Hilfsfunktionen
    def _wait(self, ms: int) -> None:
        """Wartet und lässt dabei Playwright-Ereignisse weiterlaufen."""
        try:
            if self._page is None or self._page.is_closed():
                raise BrowserClosedError()
            self._page.wait_for_timeout(ms)
        except PlaywrightError as exc:
            raise _translate_error(exc) from exc

    def _pause(self, stop_event: Event | None, low: float, high: float) -> None:
        end = time.monotonic() + random.uniform(low, high)
        while True:
            if stop_event is not None and stop_event.is_set():
                raise OperationCancelled()
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            self._wait(int(min(remaining, 0.5) * 1000))

    def _goto(self, url: str):
        try:
            response = self._page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        except PlaywrightTimeout as exc:
            raise PageLoadError("Instagram hat nicht rechtzeitig geantwortet.") from exc
        self._wait(1200)
        self._check_for_warnings()
        return response

    def _check_for_warnings(self) -> None:
        """Stoppt bei Anmeldeverlust, Sicherheitsprüfungen oder Warnhinweisen von Instagram."""
        url = self._page.url.lower()
        if "/accounts/login" in url:
            raise NotLoggedInError()
        if any(part in url for part in BLOCK_URL_PARTS):
            raise SecurityCheckError()
        try:
            texts = self._page.evaluate(_JS_WARNING_TEXTS)
        except PlaywrightError:
            return
        blob = " ".join(texts).lower().replace("’", "'")
        for phrase in BLOCK_PHRASES:
            if phrase in blob:
                log.warning("Warnhinweis erkannt: %s", phrase)
                raise SecurityCheckError()

    def _is_not_found(self, response) -> bool:
        if response is not None and response.status == 404:
            return True
        try:
            has_header = self._page.locator("header").count() > 0
            if has_header:
                return False
            body = self._page.locator("body").inner_text(timeout=5000)[:3000].lower()
        except PlaywrightError:
            return False
        return any(phrase in body for phrase in NOT_FOUND_PHRASES)

    def _wait_for_header(self) -> bool:
        try:
            self._page.wait_for_selector("header", timeout=12_000)
            return True
        except PlaywrightTimeout:
            return False

    def _profile_state(self) -> str:
        """'following' | 'requested' | 'not_following' | 'unknown' (anhand der Profil-Schaltflächen)."""
        try:
            texts = self._page.locator("header").first.get_by_role("button").all_inner_texts()
        except PlaywrightError:
            return "unknown"
        labels = [t.strip().split("\n")[0].strip() for t in texts if t and t.strip()]
        if any(_FOLLOWING_RE.match(label) for label in labels):
            return "following"
        if any(_REQUESTED_RE.match(label) for label in labels):
            return "requested"
        if any(_FOLLOW_RE.match(label) for label in labels):
            return "not_following"
        return "unknown"

    # ------------------------------------------------------------------ Eigenes Profil prüfen
    @_guard
    def verify_own_profile(self, username: str) -> None:
        """Stellt sicher, dass der Benutzername zum angemeldeten Konto gehört (eigenes Profil
        hat keine Folgen-Schaltfläche)."""
        self.ensure_logged_in()
        response = self._goto(f"{INSTAGRAM_URL}{username}/")
        if self._is_not_found(response):
            raise AccountNotFoundError(f"Das Profil @{username} wurde nicht gefunden.")
        if not self._wait_for_header():
            raise PageLoadError("Das Profil konnte nicht geladen werden.")
        if self._profile_state() in ("following", "not_following", "requested"):
            raise OwnProfileMismatchError()

    # ------------------------------------------------------------------ Selbsttest
    @_guard
    def run_ui_self_test(self, username: str) -> list[DiagnosticCheck]:
        """Prüft die Elemente, die die App für Sync und Entfolgen benötigt – ohne etwas zu ändern.

        Öffnet das eigene Profil, sucht beide Zähler und öffnet die Listen einmal kurz, um
        zu erkennen, ob Instagrams Oberfläche noch zu den Selektoren passt.
        """
        area = "Instagram-Oberfläche"
        checks: list[DiagnosticCheck] = []
        self.ensure_logged_in()
        response = self._goto(f"{INSTAGRAM_URL}{username}/")
        if self._is_not_found(response):
            return [DiagnosticCheck(
                area, "Profil", ERROR, f"@{username} wurde nicht gefunden.",
                "Username prüfen oder den Account über „Umbenennen“ korrigieren.")]
        if not self._wait_for_header():
            return [DiagnosticCheck(
                area, "Profilkopf", ERROR, "Der Profilkopf wurde nicht erkannt.",
                "Instagram hat die Oberfläche vermutlich geändert oder die Seite wurde "
                "blockiert. Bitte weder synchronisieren noch entfolgen; den Instagram-Export "
                "importieren und auf ein Programm-Update warten.")]
        checks.append(DiagnosticCheck(area, "Profilkopf", OK,
                                      "Profilseite und Profilkopf erkannt."))
        if self._profile_state() in ("following", "not_following", "requested"):
            checks.append(DiagnosticCheck(
                area, "Eigenes Profil", WARNING,
                "Das Profil zeigt eine Folgen-Schaltfläche – der gespeicherte Username "
                "gehört vermutlich nicht zur angemeldeten Sitzung.",
                "Username über „Umbenennen“ prüfen oder den richtigen Account anmelden. "
                "Synchronisieren ist dadurch geschützt, würde aber falsche Daten liefern."))
        else:
            checks.append(DiagnosticCheck(area, "Eigenes Profil", OK,
                                          "Keine Folgen-Schaltfläche – eigenes Profil erkannt."))

        found_stat = False
        for kind, label in (("followers", "Follower-Zähler"),
                            ("following", "Following-Zähler")):
            stat = self._find_stat(kind, timeout_s=8.0)
            if stat is None:
                checks.append(DiagnosticCheck(
                    area, label, ERROR, "Zähler nicht gefunden.",
                    "Instagram hat die Oberfläche vermutlich geändert. Sync und Entfolgen "
                    "können unvollständig sein; bitte den Instagram-Export importieren."))
                continue
            found_stat = True
            text = (stat.get("text") or "").strip()
            checks.append(DiagnosticCheck(area, label, OK, f"Gefunden: „{text[:60]}“"))
            expected = self._expected_from_stat(stat)
            if expected == 0:
                checks.append(DiagnosticCheck(area, f"{label}-Dialog", OK,
                                              "Laut Zähler keine Einträge – keine Liste zu prüfen."))
                continue
            try:
                self._click_stat(kind, timeout=5000)
                self._page.wait_for_selector("div[role='dialog']", timeout=10000)
                self._wait(1200)
                raw_names = self._page.evaluate(_JS_EXTRACT_NAMES, kind) or []
                names = self._filter_names(raw_names, username)
                # Kleine Listen vollständig nachladen, damit der Zähler-Abgleich stimmt.
                if expected is not None and expected <= SMALL_LIST_LIMIT:
                    stagnant = 0
                    for _ in range(12):
                        if len(names) >= expected or stagnant >= 3:
                            break
                        self._page.evaluate(_JS_MARK_SCROLLER)
                        self._page.evaluate(_JS_SCROLL_DOWN)
                        self._wait(900)
                        raw_names = self._page.evaluate(_JS_EXTRACT_NAMES, kind) or []
                        new_names = self._filter_names(raw_names, username)
                        stagnant = stagnant + 1 if new_names <= names else 0
                        names |= new_names
                checks.append(list_count_check(
                    area, f"{label}-Dialog", len(raw_names), len(names), expected))
            except PlaywrightError as exc:
                message = str(exc).splitlines()[0][:150] if str(exc) else type(exc).__name__
                checks.append(DiagnosticCheck(
                    area, f"{label}-Dialog", ERROR,
                    f"Liste ließ sich nicht öffnen: {message}",
                    "Instagram hat die Oberfläche vermutlich geändert; bitte weder "
                    "synchronisieren noch entfolgen und den Instagram-Export importieren."))
            finally:
                try:
                    self._page.keyboard.press("Escape")
                    self._wait(500)
                except PlaywrightError:
                    pass

        if not found_stat:
            checks.append(DiagnosticCheck(
                area, "Listen", ERROR, "Keiner der beiden Zähler wurde gefunden.",
                "Ohne Zähler kann die App keine Listen auslesen. Bitte den Instagram-Export "
                "importieren und auf ein Programm-Update warten."))
        return checks

    # ------------------------------------------------------------------ Listen auslesen
    @staticmethod
    def _filter_names(names, own_username: str) -> set[str]:
        """Entfernt leere Treffer, interne Instagram-Pfade und den eigenen Account."""
        own = (own_username or "").lower()
        return {name for name in (names or [])
                if name and name not in RESERVED_PATHS and name != own}

    @staticmethod
    def _expected_from_stat(data: dict | None) -> int | None:
        """Gesamtzahl aus dem Zähler-Element (title-Attribut = exakte Zahl)."""
        if not data:
            return None
        exact = parse_count(data.get("title"))
        if exact is not None:
            return exact
        text = (data.get("text") or "").lower()
        # Abgekürzte Zahlen (1,2 Mio. / 12K) sind ungenau -> keine Vollständigkeitsprüfung möglich.
        if re.search(r"\d\s*(k|m|mio|mrd|tsd|b)(?![a-zäöü])", text):
            return None
        return parse_count(text)

    def _find_stat(self, kind: str, timeout_s: float = 20.0) -> dict | None:
        """Sucht den Zähler ("123 Follower" / "456 Gefolgt") im Profilkopf anhand des sichtbaren
        Textes und markiert ihn zum Anklicken. Wartet, bis die Seite ihn nachgeladen hat."""
        deadline = time.monotonic() + timeout_s
        while True:
            data = self._page.evaluate(_JS_FIND_STAT, {"kind": kind})
            if data:
                return data
            if time.monotonic() > deadline:
                return None
            self._wait(500)

    def _click_stat(self, kind: str, timeout: int = 8000) -> None:
        """Klickt den markierten Zähler an.

        Bei manchen Accounts ist der Zähler erst verzögert klickbar oder wird von einem
        Overlay verdeckt. Dann löst ein direkter JS-Klick denselben Dialog aus.
        """
        locator = self._page.locator(f"[data-igm-stat='{kind}']").first
        try:
            locator.scroll_into_view_if_needed(timeout=3000)
        except PlaywrightError:
            pass
        try:
            locator.click(timeout=timeout)
        except PlaywrightTimeout:
            log.info("Zähler %s war nicht normal klickbar – versuche JS-Klick.", kind)
            locator.evaluate("el => el.click()")

    @_guard
    def collect_list(self, username: str, kind: str, stop_event: Event,
                     progress: ProgressFn | None = None,
                     delay: tuple[float, float] = (1.2, 2.6)) -> CollectionResult:
        """Liest 'followers' oder 'following' vollständig aus, indem der Dialog schrittweise
        gescrollt wird (wie ein Mensch). Die Vollständigkeit wird gegen die von Instagram
        angezeigte Gesamtzahl geprüft."""
        if kind not in ("followers", "following"):
            raise ValueError(kind)
        label = "Follower" if kind == "followers" else "Following"
        self.ensure_logged_in()
        response = self._goto(f"{INSTAGRAM_URL}{username}/")
        if self._is_not_found(response):
            raise AccountNotFoundError(f"Das Profil @{username} wurde nicht gefunden.")
        if not self._wait_for_header():
            raise PageLoadError("Das Profil konnte nicht geladen werden.")

        # Instagram öffnet die Listen nur per Klick (die URL ändert sich nicht, ein direkter
        # Aufruf von /followers/ funktioniert nicht) -> Zähler über den Text finden und anklicken.
        stat = self._find_stat(kind)
        if stat is None:
            raise PageLoadError(
                f"Der Zähler für die {label}-Liste wurde im Profil nicht gefunden "
                "(Instagram-Oberfläche evtl. geändert). Bitte den Instagram-Export importieren.")
        expected = self._expected_from_stat(stat)
        if expected == 0:
            log.info("%s: Zähler steht auf 0 – keine Liste zu lesen.", label)
            return CollectionResult([], 0, True)
        try:
            self._click_stat(kind, timeout=10_000)
        except PlaywrightError as exc:
            raise PageLoadError(f"Die {label}-Liste konnte nicht angeklickt werden.") from exc
        try:
            self._page.wait_for_selector("div[role='dialog']", timeout=15_000)
        except PlaywrightTimeout as exc:
            raise PageLoadError(f"Die {label}-Liste hat sich nicht geöffnet.") from exc
        self._pause(stop_event, 1.5, 2.5)

        found: set[str] = set()
        stagnant = 0
        iteration = 0
        while True:
            if stop_event.is_set():
                raise OperationCancelled()
            names = self._page.evaluate(_JS_EXTRACT_NAMES, kind)
            if names is None:
                raise PageLoadError(f"Die {label}-Liste wurde unerwartet geschlossen.")
            before = len(found)
            found |= self._filter_names(names, username)
            stagnant = 0 if len(found) > before else stagnant + 1

            if progress:
                fraction = min(1.0, len(found) / expected) if expected else None
                shown = f"{len(found)} / {expected}" if expected else str(len(found))
                progress(f"{label} werden gelesen: {shown}", fraction)

            if expected is not None and len(found) >= expected:
                break
            if stagnant >= MAX_STAGNANT_SCROLLS or iteration > 5000:
                break

            self._page.evaluate(_JS_MARK_SCROLLER)
            self._page.evaluate(_JS_SCROLL_DOWN)
            self._pause(stop_event, *delay)
            iteration += 1
            if iteration % 4 == 0:
                self._check_for_warnings()

        try:
            self._page.keyboard.press("Escape")
        except PlaywrightError:
            pass

        if expected is None:
            complete = False
        else:
            tolerance = max(2, int(expected * 0.005))
            complete = len(found) >= expected - tolerance
        log.info("%s gelesen: %d von erwartet %s (vollständig=%s)", label, len(found), expected, complete)
        return CollectionResult(sorted(found), expected, complete)

    # ------------------------------------------------------------------ Entfolgen
    def _find_unfollow_item(self):
        try:
            self._page.wait_for_selector("div[role='dialog']", timeout=4000)
        except PlaywrightTimeout:
            pass
        dialog = self._page.get_by_role("dialog")
        for locator in (dialog.get_by_role("button", name=_UNFOLLOW_ITEM_RE),
                        dialog.get_by_role("menuitem", name=_UNFOLLOW_ITEM_RE),
                        dialog.get_by_text(_UNFOLLOW_ITEM_RE),
                        self._page.get_by_role("button", name=_UNFOLLOW_ITEM_RE)):
            try:
                if locator.count() > 0:
                    return locator.first
            except PlaywrightError:
                continue
        return None

    @_guard
    def unfollow(self, username: str) -> UnfollowOutcome:
        """Entfolgt genau einen Account – nur wenn der Zustand eindeutig ist.

        Zusätzliche Sicherung: Zeigt das Profil "Folgt dir", wird NICHT entfolgt.
        """
        self.ensure_logged_in()
        response = self._goto(f"{INSTAGRAM_URL}{username}/")
        if self._is_not_found(response):
            return UnfollowOutcome.NOT_FOUND
        if not self._wait_for_header():
            return UnfollowOutcome.UNKNOWN_STATE

        header_text = self._page.locator("header").first.inner_text(timeout=5000)
        if _FOLLOWS_YOU_RE.search(header_text):
            return UnfollowOutcome.FOLLOWS_BACK

        state = self._profile_state()
        if state == "not_following":
            return UnfollowOutcome.ALREADY_NOT_FOLLOWING
        if state != "following":
            return UnfollowOutcome.UNKNOWN_STATE   # z. B. Anfrage ausstehend oder Oberfläche unklar

        button = self._page.locator("header").first.get_by_role(
            "button", name=re.compile(r"^(following|gefolgt|abonniert)\b", re.IGNORECASE))
        if button.count() == 0:
            return UnfollowOutcome.UNKNOWN_STATE
        button.first.click(timeout=8000)
        self._pause(None, 0.6, 1.2)
        self._check_for_warnings()

        # Bis zu zwei Klicks: Menü-Eintrag "Entfolgen" und ggf. Bestätigung (private Konten).
        clicked = False
        for _ in range(2):
            item = self._find_unfollow_item()
            if item is None:
                break
            item.click(timeout=8000)
            clicked = True
            self._pause(None, 0.8, 1.4)
            self._check_for_warnings()
            if self._profile_state() == "not_following":
                return UnfollowOutcome.UNFOLLOWED
        if not clicked:
            try:
                self._page.keyboard.press("Escape")
            except PlaywrightError:
                pass
            return UnfollowOutcome.UNKNOWN_STATE

        for _ in range(8):  # Ergebnis verifizieren
            self._wait(700)
            self._check_for_warnings()
            if self._profile_state() == "not_following":
                return UnfollowOutcome.UNFOLLOWED
        return UnfollowOutcome.ERROR

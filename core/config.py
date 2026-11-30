"""Zentrale Konfiguration: Pfade, Standardwerte und harte Sicherheitsgrenzen."""
from __future__ import annotations

from pathlib import Path

APP_NAME = "Insta Manager"

APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = APP_DIR / "data"
LOG_DIR = APP_DIR / "logs"
PROFILES_DIR = APP_DIR / "profiles"
DB_PATH = DATA_DIR / "instagram_manager.db"
WHITELIST_JSON = DATA_DIR / "whitelist.json"
LOG_FILE = LOG_DIR / "app.log"

# Alte Programme, die beim ersten Start importiert werden. Sie bleiben unverändert liegen.
LEGACY_ACCOUNT_APP_DIR = APP_DIR / "InstagramAccountManager"
LEGACY_ACCOUNTS_JSON = LEGACY_ACCOUNT_APP_DIR / "accounts.json"
LEGACY_PROFILES_DIR = LEGACY_ACCOUNT_APP_DIR / "profiles"
LEGACY_FOLLOWER_APP_DIR = APP_DIR / "instagram_manager"
LEGACY_DB_PATH = LEGACY_FOLLOWER_APP_DIR / "data" / "instagram_manager.db"
LEGACY_WHITELIST_JSON = LEGACY_FOLLOWER_APP_DIR / "data" / "whitelist.json"

INSTAGRAM_URL = "https://www.instagram.com/"

# Standardwerte aller globalen Einstellungen. Der Typ des Standardwerts bestimmt den Typ.
DEFAULT_SETTINGS: dict = {
    "browser_locale": "de-DE",
    "max_unfollows_per_session": 30,
    "max_unfollows_per_day": 60,
    "unfollow_delay_min": 25.0,   # Sekunden zwischen zwei Entfolgen-Aktionen
    "unfollow_delay_max": 60.0,
    "scroll_delay_min": 1.2,      # Sekunden zwischen zwei Scroll-Schritten beim Auslesen
    "scroll_delay_max": 2.6,
    "max_consecutive_errors": 3,
    "login_timeout_minutes": 15,
}

# Harte Grenzen (min, max): Selbst über die Einstellungen können diese nicht überschritten werden.
HARD_LIMITS: dict = {
    "max_unfollows_per_session": (1, 100),
    "max_unfollows_per_day": (1, 200),
    "unfollow_delay_min": (10.0, 600.0),
    "unfollow_delay_max": (15.0, 900.0),
    "scroll_delay_min": (0.8, 10.0),
    "scroll_delay_max": (1.0, 20.0),
    "max_consecutive_errors": (1, 5),
    "login_timeout_minutes": (2, 60),
}


def clamp_setting(key: str, value):
    """Wandelt einen Einstellungswert in den richtigen Typ um und begrenzt ihn auf zulässige Werte."""
    default = DEFAULT_SETTINGS[key]
    if isinstance(default, str):
        text = str(value if value is not None else "").strip()
        return text or default
    try:
        number = float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return default
    if isinstance(default, int):
        number = int(round(number))
    low, high = HARD_LIMITS.get(key, (None, None))
    if low is not None:
        number = max(low, min(high, number))
    return number


def ensure_directories() -> None:
    for directory in (DATA_DIR, LOG_DIR, PROFILES_DIR):
        directory.mkdir(parents=True, exist_ok=True)

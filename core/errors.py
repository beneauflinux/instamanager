"""Eigene Ausnahmen mit verständlichen, deutschsprachigen Meldungen."""
from __future__ import annotations


class AppError(Exception):
    """Basisklasse aller erwarteten Fehler. `message` ist für den Benutzer gedacht."""

    default_message = "Ein unbekannter Fehler ist aufgetreten."

    def __init__(self, message: str | None = None):
        self.message = message or self.default_message
        super().__init__(self.message)


class ConfigurationError(AppError):
    default_message = "Die Anwendung ist nicht vollständig eingerichtet."


class AccountError(AppError):
    default_message = "Der Account konnte nicht gespeichert werden."


class BrowserClosedError(AppError):
    default_message = (
        "Das Browserfenster wurde geschlossen. Bitte erneut mit Instagram verbinden."
    )


class NotLoggedInError(AppError):
    default_message = (
        "Du bist bei Instagram nicht (mehr) angemeldet. "
        "Bitte melde dich im Browserfenster erneut an."
    )


class LoginTimeoutError(AppError):
    default_message = "Die Anmeldung wurde nicht rechtzeitig abgeschlossen."


class PageLoadError(AppError):
    default_message = (
        "Instagram konnte nicht geladen werden oder die Seite verhält sich unerwartet."
    )


class ConnectionLostError(AppError):
    default_message = (
        "Die Internetverbindung wurde unterbrochen oder Instagram ist nicht erreichbar."
    )


class SecurityCheckError(AppError):
    default_message = (
        "Instagram zeigt eine Warnung oder Sicherheitsprüfung. Alle Aktionen wurden "
        "aus Sicherheitsgründen gestoppt. Bitte erledige die Prüfung manuell im Browser "
        "und warte einige Zeit, bevor du fortfährst."
    )


class AccountNotFoundError(AppError):
    default_message = "Der Account existiert nicht (mehr)."


class OwnProfileMismatchError(AppError):
    default_message = (
        "Der eingetragene Benutzername gehört nicht zum angemeldeten Instagram-Konto."
    )


class IncompleteDataError(AppError):
    default_message = "Die vorhandenen Daten sind unvollständig oder nicht vorhanden."


class LimitReachedError(AppError):
    default_message = "Das Sicherheitslimit ist erreicht."


class OperationCancelled(AppError):
    default_message = "Der Vorgang wurde abgebrochen."


class ExportFormatError(AppError):
    default_message = "Der Instagram-Export konnte nicht gelesen werden."

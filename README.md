# Insta Manager

Lokales Windows-Desktop-Programm zur Verwaltung mehrerer Instagram-Accounts und zur
Auswertung der eigenen Follower. Es vereint den früheren **Instagram Account Manager**
(persistente Sitzung pro Account) und den **Instagram Follower Manager** (Follower zählen,
vergleichen, auswerten, vorsichtig entfolgen).

> **Wichtig:** Instagram schränkt automatisierte Zugriffe in seinen Nutzungsbedingungen ein.
> Instagram kann Konten bei auffälligem Verhalten vorübergehend sperren oder einschränken.
> Die Nutzung erfolgt auf eigene Verantwortung. Das Programm ist bewusst langsam und
> konservativ; Sicherheitsprüfungen werden niemals umgangen.

## Funktionen

- Mehrere Accounts verwalten: hinzufügen, umbenennen, entfernen, jeweils mit eigenem
  persistenten Browser-Profil.
- Follower und Following pro Account zählen und vergleichen:
  gegenseitig, „folgen mir nicht zurück“, „ich folge nicht zurück“.
- Verlauf: neue Follower, „wer hat mir entfolgt?“ und eigene Entfolgungen – wird bei
  jeder Synchronisierung und jedem Import fortgeschrieben.
- Batch-Sync: alle bereits geöffneten Accounts nacheinander synchronisieren, mit Fortschritt
  pro Account und Zusammenfassung. Fehlende Logins oder ein Fehler bei einem Account
  stoppen die übrigen nicht.
- Diagnose/Selbsttest: prüft Playwright und Chromium, Datenbank-Integrität, Ordner und
  offene Sessions. Der Oberflächentest erkennt, ob Profilkopf, Follower-Zähler und
  Listen-Dialog von Instagram noch wie erwartet aufgebaut sind. Er zählt nur echte
  Listenzeilen (Status-Button), ignoriert doppelte Avatar-/Username-Links, eingebettete
  Mini-Profilkarten sowie „Für dich vorgeschlagen“ und warnt bei Abweichungen zum Zähler.
- Offiziellen Instagram-Export (JSON/HTML, ZIP oder Ordner) importieren.
- Listen durchsuchen, filtern, als CSV exportieren; Gesamtdaten als JSON.
- Ausnahmeliste (global): geschützte Accounts werden nie automatisch entfolgt.
- Entfolgen nur nach Vorschau und ausdrücklicher Bestätigung, mit Sitzungs-/Tageslimits,
  Zufallspausen, Stopp bei Warnungen und vollständigem Aktionsprotokoll.
- Automatische Übernahme der alten Accounts, Follower-Daten und – wenn möglich –
  der bestehenden Instagram-Sitzungen aus den beiden Vorgängerprogrammen.

## Installation

Voraussetzung: Windows 10/11, Python 3.10 oder neuer.

```bat
py -3 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

Alternativ genügt ein Doppelklick auf `start.bat`; das Skript installiert die Abhängigkeiten
und Chromium und startet die App.

## Start

```bat
python main.py
```

oder `start.bat`.

## Bedienung

1. **+ Account hinzufügen** – es öffnet sich ein Chromium-Fenster mit Instagram. Melde dich
   dort manuell an (inkl. Zwei-Faktor). Der Username wird automatisch erkannt; falls nicht,
   hilft **Umbenennen**. Passwörter werden nie gespeichert.
2. **Konto öffnen / anmelden** zeigt das gespeicherte Browserfenster. Jeder Account hat eine
   eigene Sitzung; mehrere Accounts können gleichzeitig geöffnet sein.
3. **Jetzt synchronisieren** liest Follower und Following über den Browser aus. Alternativ
   im Dashboard den **Instagram-Export importieren** (zuverlässiger bei großen Accounts).
   **Alle geöffneten synchronisieren** arbeitet die offenen Accounts nacheinander ab und
   zeigt am Ende, was vollständig, unvollständig, übersprungen oder fehlgeschlagen ist.
4. **Nicht-Follower / Follower / Following** zeigen die Listen des ausgewählten Accounts.
   Doppelklick öffnet das Profil im normalen Browser. **Verlauf** zeigt die Änderungen seit
   dem letzten Abgleich (der erste Abgleich setzt den Ausgangsstand).
5. **Ausnahmen** schützt Accounts dauerhaft vor automatischem Entfolgen.
   **Diagnose** prüft die Installation und – für den ausgewählten Account – die
   Instagram-Oberfläche. Der Test ändert nichts und öffnet bei Bedarf den Browser.
6. **Entfolgen** startet nur nach einer Vorschau, in der das Wort `ENTFOLGEN` eingetippt
   werden muss. Der Stopp-Knopf bricht jederzeit ab.

## Übernahme der alten Programme

Beim ersten Start importiert die App automatisch, sofern vorhanden:

- `InstagramAccountManager/accounts.json` → Account-Liste
- `instagram_manager/data/instagram_manager.db` → Follower-/Following-Daten, Einstellungen,
  Sync-Verlauf und Protokoll (zugeordnet zum dort eingetragenen Account)
- die alten Whitelist-Einträge

Außerdem werden die in den alten Qt-Profilen gespeicherten Instagram-Cookies beim ersten
Öffnen des jeweiligen Accounts einmalig in die neuen Playwright-Profile übernommen. Das
gelingt in der Regel ohne erneute Anmeldung; falls Instagram die Sitzung ablehnt, melde dich
einfach einmal neu an. Die beiden alten Ordner werden **nicht verändert** und bleiben als
Backup liegen. Sie sind nicht Teil des Repositorys.

## Daten und Datenschutz

- `data/` enthält die lokale SQLite-Datenbank und die Whitelist.
- `profiles/<account-id>/` enthält die Browser-Sitzung des jeweiligen Accounts.
- `logs/` enthält technische Protokolle.

Diese Ordner enthalten persönliche Daten und dürfen nicht veröffentlicht oder weitergegeben
werden. Sie sind in `.gitignore` ausgeschlossen. Entfernte Accounts werden aus der Liste und
der Datenbank gelöscht; der Browser-Speicher bleibt absichtlich erhalten, damit eine Sitzung
nicht versehentlich verloren geht.

## Sicherheitskonzept

- Keine Aktion auf unvollständigen Daten: Ist eine Synchronisierung unvollständig, ist das
  Entfolgen gesperrt.
- Ausnahmeliste wird beim Planen und unmittelbar vor jeder Aktion erneut geprüft.
- Vor jedem Entfolgen wird das Profil geöffnet und der Zustand geprüft; „Folgt dir“ oder
  unklare Zustände führen zum Überspringen.
- Harte Obergrenzen für Sitzung, Tag und Pausen; sofortiger Stopp bei Instagram-Warnungen,
  Abmeldung, Browser-/Verbindungsproblemen oder drei Fehlern in Folge.
- Jede Aktion landet im lokalen Aktionsprotokoll (einstellbar als CSV exportierbar).

## Tests

```bash
python -m unittest discover -s tests -v
```

Die Tests decken Account-Verwaltung, Datenisolation, Migration, Export-Parser, Whitelist,
Vergleich und die Sicherheitslogik des Entfolgens ab. GUI und echte Instagram-Zugriffe werden
nicht automatisiert getestet.

## Projektstruktur

```
main.py                 Einstiegspunkt
browser/                Playwright-Browser und Multi-Account-Worker
core/                   Accounts, Migration, Follower-Logik, Entfolgen, Export
database/               SQLite-Schema und Datenzugriff
gui/                    CustomTkinter-Oberfläche
tests/                  Unit-Tests ohne GUI/Browser
data/                   Lokale Datenbank (nicht im Git)
profiles/               Persistente Browser-Profile (nicht im Git)
logs/                   Protokolle (nicht im Git)
```

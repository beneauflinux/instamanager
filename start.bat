@echo off
cd /d "%~dp0"
echo Installiere Abhaengigkeiten ...
py -3 -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Die Abhaengigkeiten konnten nicht installiert werden. Bitte Python pruefen.
  pause
  exit /b 1
)
echo Installiere Chromium fuer Playwright ...
py -3 -m playwright install chromium
if errorlevel 1 (
  echo.
  echo Chromium konnte nicht installiert werden.
  pause
  exit /b 1
)
py -3 main.py
if errorlevel 1 pause

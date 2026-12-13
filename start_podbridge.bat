@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Brak .venv - uruchom najpierw install_windows.bat
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m podbridge
if errorlevel 1 pause

@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Brak .venv - uruchom najpierw install_windows.bat
  pause
  exit /b 1
)
".venv\Scripts\python.exe" tools\check_online_tags.py
pause

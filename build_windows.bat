@echo off
rem Builds the portable PodBridge folder + zip. Needs Python 3.12+ (same as install_windows.bat).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv || goto :fail
)
".venv\Scripts\python.exe" -m pip install --upgrade pip || goto :fail
".venv\Scripts\python.exe" -m pip install -e . pyinstaller || goto :fail
".venv\Scripts\python.exe" -m PyInstaller packaging\podbridge.spec --noconfirm --clean || goto :fail
copy /y LICENSE dist\PodBridge\ >nul
copy /y README.md dist\PodBridge\ >nul
copy /y THIRD_PARTY.md dist\PodBridge\ >nul
echo This file makes PodBridge portable: settings, library and backups are kept in the PodBridgeData folder next to PodBridge.exe. Delete this file to use your Windows profile instead.> dist\PodBridge\portable.txt
powershell -NoProfile -Command "Compress-Archive -Path 'dist\PodBridge' -DestinationPath 'dist\PodBridge-portable.zip' -Force" || goto :fail
echo.
echo Done: dist\PodBridge-portable.zip  (unzip anywhere and run PodBridge.exe)
pause
exit /b 0
:fail
echo Build failed.
pause
exit /b 1

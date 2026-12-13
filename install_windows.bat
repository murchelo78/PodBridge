@echo off
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY where python >nul 2>nul && set PY=python
if not defined PY (
  echo Python 3.12+ not found. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
%PY% --version
%PY% -m venv .venv || goto :fail
call ".venv\Scripts\activate.bat" || goto :fail
python -m pip install --upgrade pip || goto :fail
python -m pip install -e . || goto :fail
echo.
echo Done. Start PodBridge with run_podbridge.bat
pause
exit /b 0
:fail
echo.
echo INSTALL FAILED - copy the messages above and send them.
pause
exit /b 1

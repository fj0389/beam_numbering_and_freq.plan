@echo off
REM Start the beamplan browser interface (double-click this file)
cd /d "%~dp0"
set PY=python
where python >nul 2>nul || set PY=py
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.10 or newer from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" during the installation, then try again.
  pause
  exit /b 1
)
echo Installing / checking the required libraries (first time can take a few minutes)...
%PY% -m pip install -q -r requirements.txt
echo.
echo Starting beamplan. Keep this window open while you use the tool; close it to stop.
%PY% -m beamplan.web
pause

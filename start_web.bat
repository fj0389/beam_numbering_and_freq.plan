@echo off
REM Start the beamplan browser interface (double-click this file)
cd /d "%~dp0"
python -m pip install -q -r requirements.txt
python -m beamplan.web
pause

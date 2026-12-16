#!/bin/bash
# Start the beamplan browser interface on macOS (double-click this file).
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 was not found. Install Python 3.10 or newer from https://www.python.org/downloads/"
  read -r -p "Press Enter to close." _; exit 1
fi
if [ ! -x .venv/bin/python ]; then
  echo "First start: creating a private Python environment in this folder (.venv)..."
  python3 -m venv .venv || { read -r -p "Could not create it. Press Enter to close." _; exit 1; }
fi
echo "Installing / checking the required libraries (first time can take a few minutes)..."
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -r requirements.txt || { read -r -p "Install failed. Press Enter to close." _; exit 1; }
echo
echo "Starting beamplan. Keep this window open while you use the tool; close it to stop."
.venv/bin/python -m beamplan.web

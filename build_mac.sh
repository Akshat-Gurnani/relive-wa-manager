#!/usr/bin/env bash
# Local macOS helper: set up a venv, run the tests, and (optionally) build a Mac app for smoke testing.
# Usage: ./build_mac.sh          # install + test
#        ./build_mac.sh --build  # also run PyInstaller
set -euo pipefail
cd "$(dirname "$0")"

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

python -m pytest tests -q

if [[ "${1:-}" == "--build" ]]; then
  pyinstaller --noconfirm --onefile --windowed \
    --name ReliveWAManager --paths . \
    --add-data "src/web/static:src/web/static" \
    --collect-all customtkinter --collect-all playwright \
    src/main.py
  echo "Built: dist/ReliveWAManager"
fi

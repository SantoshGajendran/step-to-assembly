#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo "=== STEP-to-Assembly One-Time Setup (macOS/Linux) ==="
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r backend/requirements.txt playwright
python -m playwright install chromium

cd frontend
npm install
npm run build
cd ..

cd desktop
npm install
cd ..

echo "Setup complete. Run ./start.sh to launch the app."

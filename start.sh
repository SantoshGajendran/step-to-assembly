#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ -f ".venv/bin/activate" ]; then
  source .venv/bin/activate
fi

if [ -x "desktop/node_modules/.bin/electron" ]; then
  cd desktop
  exec npm start
fi

echo "Launching STEP-to-Assembly Web App on http://127.0.0.1:8000 ..."
(sleep 3 && (open http://127.0.0.1:8000 2>/dev/null || xdg-open http://127.0.0.1:8000 2>/dev/null || true)) &
exec python3 -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000

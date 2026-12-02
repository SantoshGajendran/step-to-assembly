@echo off
setlocal
echo === STEP-to-Assembly One-Time Setup (Windows) ===
cd /d "%~dp0"

if not exist ".venv" (
  echo Creating Python virtual environment...
  python -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r backend\requirements.txt playwright
python -m playwright install chromium

echo Building frontend...
cd frontend
call npm install
call npm run build
cd ..

echo Installing Electron desktop wrapper...
cd desktop
call npm install
cd ..

echo Setup complete. Run start.bat to launch the app.
pause

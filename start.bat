@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\activate.bat" (
  call .venv\Scripts\activate.bat
)

if exist "desktop\node_modules\.bin\electron.cmd" (
  echo Launching STEP-to-Assembly Desktop App...
  cd desktop
  start "" cmd /c "npm start"
  exit /b 0
)

echo Launching STEP-to-Assembly Web App on http://127.0.0.1:8000 ...
start "" cmd /c "timeout /t 3 >nul && start http://127.0.0.1:8000"
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000

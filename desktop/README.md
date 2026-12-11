# STEP-to-Assembly Desktop Wrapper

## Single-Instance Protection
`desktop/main.js` acquires an OS-level lock via `app.requestSingleInstanceLock()` before booting the local FastAPI backend. If a second instance is launched, it exits immediately and focuses the existing application window, preventing port collisions and concurrent writes to `CACHE_DIR`.

## Offline Playwright Chromium Bundling (Air-Gapped Installs)
PDF generation renders HTML sheets via headless Chromium (Playwright / system Chrome / Edge). For air-gapped environments:

1. On a connected machine with the same OS/architecture, download the Playwright Chromium revision:
   ```powershell
   python -m playwright install chromium
   ```
2. Copy the downloaded Playwright browser directory (on Windows, `%LOCALAPPDATA%\ms-playwright`) into `resources/ms-playwright` alongside the packaged desktop binary.
3. Set `PLAYWRIGHT_BROWSERS_PATH` to that bundled directory (or rely on system-installed Edge/Chrome detected automatically by `backend/app/browser_utils.py`).
4. Verify capabilities at runtime via `GET /api/health` (`capabilities.chromium: true`).

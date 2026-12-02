const { app, BrowserWindow, dialog, ipcMain } = require('electron');
const { spawn } = require('child_process');
const http = require('http');
const path = require('path');

let backendProc = null;
let mainWindow = null;
const PORT = 8765;

function getBackendDir() {
  if (app.isPackaged) {
    return path.join(process.resourcesPath, 'backend');
  }
  return path.resolve(__dirname, '..', 'backend');
}

function waitForHealth(retries = 60) {
  return new Promise((resolve, reject) => {
    const attempt = (left) => {
      http
        .get(`http://127.0.0.1:${PORT}/api/health`, (res) => {
          if (res.statusCode === 200) return resolve();
          if (left <= 0) return reject(new Error('Backend health timeout'));
          setTimeout(() => attempt(left - 1), 400);
        })
        .on('error', () => {
          if (left <= 0) return reject(new Error('Backend failed to start'));
          setTimeout(() => attempt(left - 1), 400);
        });
    };
    attempt(retries);
  });
}

function startBackend() {
  const py = process.platform === 'win32' ? 'python' : 'python3';
  const backendDir = getBackendDir();
  backendProc = spawn(
    py,
    ['-m', 'uvicorn', 'app.main:app', '--app-dir', backendDir, '--host', '127.0.0.1', '--port', String(PORT)],
    { stdio: 'pipe', windowsHide: true }
  );
  backendProc.stderr.on('data', (d) => console.error('[backend]', d.toString()));
}

function stopBackend() {
  if (backendProc && !backendProc.killed) {
    backendProc.kill();
    backendProc = null;
  }
}

ipcMain.handle('select-folder', async () => {
  const res = await dialog.showOpenDialog(mainWindow, {
    properties: ['openDirectory', 'createDirectory'],
  });
  return res.canceled ? null : res.filePaths[0];
});

app.whenReady().then(async () => {
  startBackend();
  await waitForHealth();

  mainWindow = new BrowserWindow({
    width: 1440,
    height: 920,
    title: 'STEP-to-Assembly',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  mainWindow.setMenuBarVisibility(false);
  mainWindow.loadURL(`http://127.0.0.1:${PORT}/`);
});

app.on('before-quit', stopBackend);
app.on('window-all-closed', () => {
  stopBackend();
  if (process.platform !== 'darwin') app.quit();
});

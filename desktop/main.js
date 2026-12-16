const { app, BrowserWindow, dialog, ipcMain } = require('electron');
const { spawn, spawnSync } = require('child_process');
const fs = require('fs');
const http = require('http');
const net = require('net');
const path = require('path');

let backendProc = null;
let mainWindow = null;
let serverPort = 8765;

function getBackendDir() {
  if (app.isPackaged) {
    return path.join(process.resourcesPath, 'backend');
  }
  return path.resolve(__dirname, '..', 'backend');
}

function resolvePythonExecutable() {
  if (process.env.STEP_PYTHON && fs.existsSync(process.env.STEP_PYTHON)) {
    return process.env.STEP_PYTHON;
  }
  const rootDir = app.isPackaged ? process.resourcesPath : path.resolve(__dirname, '..');
  const venvPy =
    process.platform === 'win32'
      ? path.join(rootDir, '.venv', 'Scripts', 'python.exe')
      : path.join(rootDir, '.venv', 'bin', 'python');
  if (fs.existsSync(venvPy)) {
    return venvPy;
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}

function findFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const addr = srv.address();
      const port = typeof addr === 'object' && addr ? addr.port : 8765;
      srv.close(() => resolve(port));
    });
  });
}

function waitForHealth(port, retries = 60) {
  return new Promise((resolve, reject) => {
    const attempt = (left) => {
      http
        .get(`http://127.0.0.1:${port}/api/health`, (res) => {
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

function startBackend(port) {
  const py = resolvePythonExecutable();
  const backendDir = getBackendDir();
  const env = { ...process.env };
  if (app.isPackaged) {
    env.STEP_CACHE_DIR = path.join(app.getPath('userData'), 'cache');
    env.STEP_OUTPUT_DIR = path.join(app.getPath('documents'), 'STEP-to-Assembly');
  }
  backendProc = spawn(
    py,
    ['-m', 'uvicorn', 'app.main:app', '--app-dir', backendDir, '--host', '127.0.0.1', '--port', String(port)],
    { stdio: 'pipe', windowsHide: true, env }
  );
  // Drain stdout continuously so Windows/Node pipe buffers never fill and deadlock uvicorn.
  if (backendProc.stdout) {
    backendProc.stdout.on('data', (d) => {
      if (!app.isPackaged) console.log('[backend]', d.toString().trimEnd());
    });
  }
  if (backendProc.stderr) {
    backendProc.stderr.on('data', (d) => console.error('[backend]', d.toString().trimEnd()));
  }
  backendProc.on('error', (err) => {
    console.error('[backend] Failed to spawn backend process:', err);
  });
  backendProc.on('exit', (code, signal) => {
    if (code !== null && code !== 0) {
      console.error(`[backend] Process exited unexpectedly (code=${code}, signal=${signal})`);
    }
  });
}

function stopBackend() {
  if (backendProc && !backendProc.killed) {
    const pid = backendProc.pid;
    if (process.platform === 'win32' && pid) {
      try {
        spawnSync('taskkill', ['/pid', String(pid), '/T', '/F'], { windowsHide: true });
      } catch (e) {
        backendProc.kill();
      }
    } else {
      backendProc.kill('SIGTERM');
    }
    backendProc = null;
  }
}

ipcMain.handle('select-folder', async () => {
  const res = await dialog.showOpenDialog(mainWindow, {
    properties: ['openDirectory', 'createDirectory'],
  });
  return res.canceled ? null : res.filePaths[0];
});

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  async function createAppWindow() {
    serverPort = await findFreePort();
    startBackend(serverPort);
    await waitForHealth(serverPort);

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
    mainWindow.on('closed', () => {
      mainWindow = null;
    });
    await mainWindow.loadURL(`http://127.0.0.1:${serverPort}/`);
  }

  app.whenReady()
    .then(createAppWindow)
    .catch((err) => {
      console.error('[desktop] Startup failed:', err);
      dialog.showErrorBox(
        'STEP-to-Assembly Failed to Start',
        `Unable to start local backend service.\n\n${err && err.message ? err.message : String(err)}`
      );
      stopBackend();
      app.quit();
    });

  app.on('activate', () => {
    if (!mainWindow) {
      createAppWindow().catch((err) => {
        console.error('[desktop] Window restore failed:', err);
      });
    }
  });
}

app.on('before-quit', stopBackend);
app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    stopBackend();
    app.quit();
  }
});

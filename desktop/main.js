const { app, BrowserWindow, Menu, shell, ipcMain, dialog, desktopCapturer, session } = require('electron');
const { exec } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const WebSocket = require('ws');

// Standalone AI CLI Hub — forbinder DIREKTE til din AI CLI Hub-server (aldrig andre apps)
const LAN_CANDIDATES = [
  'http://localhost:8560',
  'http://ai-hub.local',
];

const cfgPath = () => path.join(app.getPath('userData'), 'config.json');

function loadConfig() {
  try {
    return {
      serverUrl: '',
      pcControlEnabled: true,
      confirmCommands: false,
      ...JSON.parse(fs.readFileSync(cfgPath(), 'utf8')),
    };
  } catch {
    return { serverUrl: '', pcControlEnabled: true, confirmCommands: false };
  }
}

function saveConfig(patch) {
  const next = { ...loadConfig(), ...patch };
  fs.mkdirSync(path.dirname(cfgPath()), { recursive: true });
  fs.writeFileSync(cfgPath(), JSON.stringify(next, null, 2), 'utf8');
  return next;
}

async function probeUrl(url) {
  try {
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), 3000);
    const res = await fetch(url.replace(/\/$/, '') + '/api/health', { signal: ctrl.signal });
    clearTimeout(t);
    return res.ok;
  } catch {
    return false;
  }
}

async function resolveServerUrl() {
  const cfg = loadConfig();
  if (cfg.serverUrl) {
    if (await probeUrl(cfg.serverUrl)) return cfg.serverUrl;
  }
  for (const url of LAN_CANDIDATES) {
    if (await probeUrl(url)) return url;
  }
  return null;
}

let mainWindow = null;
let activeBaseUrl = '';
let companionWs = null;
let companionTimer = null;
let lastTryWithoutLogin = 0;

// ==================== LOCAL PC CONTROL COMPANION ====================
async function captureScreenBase64() {
  const sources = await desktopCapturer.getSources({
    types: ['screen'],
    thumbnailSize: { width: 1920, height: 1080 },
  });
  if (!sources.length) throw new Error('Ingen skærm fundet (tjek Skærmoptagelse-tilladelse i macOS Indstillinger)');
  const png = sources[0].thumbnail.toPNG();
  return png.toString('base64');
}

function runLocalCommand(command, cwd, timeout) {
  return new Promise((resolve) => {
    exec(
      command,
      {
        cwd: cwd || os.homedir(),
        timeout,
        maxBuffer: 2 * 1024 * 1024,
      },
      (error, stdout, stderr) => {
        resolve({
          ok: !error,
          exit_code: error ? (error.code || 1) : 0,
          stdout: String(stdout || '').slice(0, 16000),
          stderr: String(stderr || '').slice(0, 8000),
        });
      }
    );
  });
}

async function handleCompanionCommand(ws, msg) {
  const cfg = loadConfig();
  const { req_id, action, payload } = msg;
  // Hubben venter kun så længe. Ældre hubber sender ingen frist med og venter 30 sekunder.
  const deadline = Date.now() + (Number(msg.timeout_s) || 30) * 1000 - 1000;
  const sendReply = (data) => {
    if (ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'response', req_id, ...data }));
    }
  };

  if (!cfg.pcControlEnabled && action !== 'ping') {
    return sendReply({ ok: false, error: 'Lokal PC-kontrol er slået fra i AI CLI Hub Desktop' });
  }

  try {
    if (action === 'ping') {
      return sendReply({ ok: true, hostname: os.hostname(), platform: process.platform });
    }
    if (action === 'screenshot') {
      const b64 = await captureScreenBase64();
      return sendReply({ ok: true, data_base64: b64 });
    }
    if (action === 'exec') {
      const cmd = String(payload?.command || '');
      if (cfg.confirmCommands && mainWindow) {
        const ans = await dialog.showMessageBox(mainWindow, {
          type: 'question',
          buttons: ['Tillad', 'Afvis'],
          defaultId: 0,
          cancelId: 1,
          signal: AbortSignal.timeout(Math.max(0, deadline - Date.now())),
          title: 'AI CLI Hub · Lokal kommando',
          message: 'AI-agenten vil køre denne kommando på din PC:',
          detail: cmd,
        });
        if (ans.response !== 0 && Date.now() < deadline) {
          return sendReply({ ok: false, error: 'Afvist af bruger' });
        }
      }
      // Er der logget ud eller skiftet server, mens der blev spurgt, må den heller ikke køres.
      if (ws !== companionWs) return;
      const left = deadline - Date.now();
      if (left <= 0) return sendReply({ ok: false, error: 'Der blev ikke svaret i tide, så kommandoen er ikke kørt' });
      const res = await runLocalCommand(cmd, payload?.cwd, Math.min(25000, left));
      return sendReply(res);
    }
    if (action === 'open') {
      const target = String(payload?.target || '');
      await shell.openExternal(target);
      return sendReply({ ok: true });
    }
    return sendReply({ ok: false, error: `Ukendt handling: ${action}` });
  } catch (err) {
    return sendReply({ ok: false, error: String(err.message || err) });
  }
}

function closeCompanion() {
  const ws = companionWs;
  companionWs = null;
  lastTryWithoutLogin = 0;
  if (ws) ws.terminate();
}

async function connectCompanion() {
  const baseUrl = activeBaseUrl;
  if (!baseUrl || companionWs) return;
  try {
    const cookies = await session.defaultSession.cookies.get({ url: baseUrl });
    if (companionWs || baseUrl !== activeBaseUrl) return; // skiftet imens
    const cookieHeader = cookies.map((c) => `${c.name}=${c.value}`).join('; ');
    if (!cookieHeader.includes('ai_hub_session=')) {
      // Med Tailscale er der ingen login-cookie, så hubben må selv afgøre det. Uden login prøves kun en gang i minuttet.
      if (Date.now() - lastTryWithoutLogin < 60000) return;
      lastTryWithoutLogin = Date.now();
    }

    const wsUrl = baseUrl.replace(/^http/, 'ws').replace(/\/$/, '') + '/ws/companion';
    const ws = new WebSocket(wsUrl, { headers: cookieHeader ? { Cookie: cookieHeader } : {} });
    companionWs = ws;

    ws.on('open', () => {
      const cfg = loadConfig();
      ws.send(JSON.stringify({
        type: 'hello',
        hostname: os.hostname(),
        platform: process.platform,
        control_enabled: cfg.pcControlEnabled,
      }));
    });
    ws.on('message', (raw) => {
      if (ws !== companionWs) return;
      try {
        const msg = JSON.parse(String(raw));
        if (msg.type === 'command') handleCompanionCommand(ws, msg);
      } catch {}
    });
    const gone = () => { if (companionWs === ws) companionWs = null; };
    ws.on('close', gone);
    ws.on('error', gone);
  } catch {}
}

function sendCompanionStatus() {
  if (companionWs && companionWs.readyState === WebSocket.OPEN) {
    const cfg = loadConfig();
    companionWs.send(JSON.stringify({ type: 'status', control_enabled: cfg.pcControlEnabled }));
  }
}

// ==================== MENU & WINDOW ====================
function createMenu() {
  const cfg = loadConfig();
  const isMac = process.platform === 'darwin';
  const template = [
    ...(isMac ? [{
      label: app.name,
      submenu: [
        { role: 'about', label: 'Om AI CLI Hub' },
        { type: 'separator' },
        { role: 'hide' },
        { role: 'hideOthers' },
        { role: 'unhide' },
        { type: 'separator' },
        { role: 'quit', label: 'Afslut AI CLI Hub' },
      ],
    }] : []),
    {
      label: 'Server',
      submenu: [
        {
          label: 'Skift server-URL…',
          accelerator: 'CmdOrCtrl+,',
          click: () => mainWindow && mainWindow.loadFile(path.join(__dirname, 'connect.html')),
        },
        {
          label: 'Direkte LAN (http://localhost:8560)',
          click: () => {
            saveConfig({ serverUrl: 'http://localhost:8560' });
            openServer('http://localhost:8560');
          },
        },
        {
          label: 'Lokal DNS (http://ai-hub.local)',
          click: () => {
            saveConfig({ serverUrl: 'http://ai-hub.local' });
            openServer('http://ai-hub.local');
          },
        },
      ],
    },
    {
      label: 'PC-kontrol',
      submenu: [
        {
          label: 'Tillad AI at styre denne PC (Skærmbillede & Kommandoer)',
          type: 'checkbox',
          checked: cfg.pcControlEnabled,
          click: (item) => {
            saveConfig({ pcControlEnabled: item.checked });
            sendCompanionStatus();
          },
        },
        {
          label: 'Spørg mig før hver lokal kommando',
          type: 'checkbox',
          checked: cfg.confirmCommands,
          click: (item) => saveConfig({ confirmCommands: item.checked }),
        },
      ],
    },
    { role: 'editMenu', label: 'Rediger' },
    {
      label: 'Vis',
      submenu: [
        { role: 'reload', label: 'Genindlæs' },
        { role: 'forceReload', label: 'Tving genindlæsning' },
        { type: 'separator' },
        { role: 'resetZoom' },
        { role: 'zoomIn' },
        { role: 'zoomOut' },
        { type: 'separator' },
        { role: 'togglefullscreen' },
      ],
    },
    { role: 'windowMenu', label: 'Vindue' },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function openServer(url) {
  const next = url.replace(/\/$/, '');
  if (next !== activeBaseUrl) closeCompanion();
  activeBaseUrl = next;
  if (mainWindow) mainWindow.loadURL(activeBaseUrl);
  setTimeout(connectCompanion, 1500);
}

ipcMain.handle('get-config', () => loadConfig());
ipcMain.handle('save-server-url', async (_ev, url) => {
  const clean = String(url || '').trim().replace(/\/$/, '');
  if (!clean.startsWith('http://') && !clean.startsWith('https://')) {
    throw new Error('URL skal starte med http:// eller https://');
  }
  saveConfig({ serverUrl: clean });
  openServer(clean);
  return { ok: true };
});

async function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1400,
    height: 900,
    minWidth: 760,
    minHeight: 540,
    resizable: true,
    backgroundColor: '#13151b',
    title: 'AI CLI Hub',
    titleBarStyle: process.platform === 'darwin' ? 'hiddenInset' : 'default',
    trafficLightPosition: process.platform === 'darwin' ? { x: 14, y: 14 } : undefined,
    icon: path.join(__dirname, 'assets', 'icon.png'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });

  mainWindow.webContents.on('did-finish-load', () => {
    connectCompanion();
  });

  mainWindow.webContents.on('did-fail-load', (_e, code, _desc, url) => {
    if (url && !url.startsWith('file://')) {
      mainWindow.loadFile(path.join(__dirname, 'connect.html'));
    }
  });

  const best = await resolveServerUrl();
  if (best) {
    openServer(best);
  } else {
    mainWindow.loadFile(path.join(__dirname, 'connect.html'));
  }

  companionTimer = setInterval(connectCompanion, 8000);
}

// Tillad mikrofon (MediaRecorder) i Desktop-appen også over lokal LAN HTTP
try {
  const initCfg = loadConfig();
  const origins = ['http://localhost:8560', 'http://ai-hub.local'];
  if (initCfg.serverUrl && initCfg.serverUrl.startsWith('http://')) origins.push(initCfg.serverUrl.replace(/\/$/, ''));
  app.commandLine.appendSwitch('unsafely-treat-insecure-origin-as-secure', origins.join(','));
} catch {}

app.whenReady().then(() => {
  try {
    session.defaultSession.setPermissionRequestHandler((_wc, permission, cb) => {
      cb(['media', 'microphone', 'audioCapture', 'notifications'].includes(permission));
    });
  } catch {}
  // Log ud i vinduet lukker også hubbens adgang til pc'en. "overwrite" er et nyt login oven i det gamle.
  session.defaultSession.cookies.on('changed', (_ev, cookie, cause, removed) => {
    if (cookie.name !== 'ai_hub_session' || !removed || cause === 'overwrite' || !activeBaseUrl) return;
    if (cookie.domain.replace(/^\./, '') === new URL(activeBaseUrl).hostname) closeCompanion();
  });
  createMenu();
  createWindow();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  if (companionTimer) clearInterval(companionTimer);
  if (process.platform !== 'darwin') app.quit();
});

const { app, BrowserWindow, Menu, shell, ipcMain, dialog } = require('electron');
const fs = require('fs');
const path = require('path');

const DEFAULT_CANDIDATES = [
  'http://ai-hub.local',
  'http://localhost:8560',
  'https://ai-hub.example.com',
];

const cfgPath = () => path.join(app.getPath('userData'), 'config.json');

function loadConfig() {
  try {
    return JSON.parse(fs.readFileSync(cfgPath(), 'utf8'));
  } catch {
    return { serverUrl: '' };
  }
}

function saveConfig(cfg) {
  fs.mkdirSync(path.dirname(cfgPath()), { recursive: true });
  fs.writeFileSync(cfgPath(), JSON.stringify(cfg, null, 2), 'utf8');
}

async function probeUrl(url) {
  try {
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), 2200);
    const res = await fetch(url.replace(/\/$/, '') + '/api/health', { signal: ctrl.signal });
    clearTimeout(t);
    return res.ok;
  } catch {
    return false;
  }
}

async function resolveBestUrl() {
  const cfg = loadConfig();
  if (cfg.serverUrl) {
    return cfg.serverUrl;
  }
  for (const url of DEFAULT_CANDIDATES.slice(0, 2)) {
    if (await probeUrl(url)) return url;
  }
  return DEFAULT_CANDIDATES[2];
}

let mainWindow = null;

function createMenu() {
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
          label: 'Forbind til LAN (http://localhost:8560)',
          click: () => {
            saveConfig({ serverUrl: 'http://localhost:8560' });
            mainWindow && mainWindow.loadURL('http://localhost:8560');
          },
        },
        {
          label: 'Forbind via ai-hub.local',
          click: () => {
            saveConfig({ serverUrl: 'http://ai-hub.local' });
            mainWindow && mainWindow.loadURL('http://ai-hub.local');
          },
        },
        {
          label: 'Forbind udefra (Reverse Proxy)',
          click: () => {
            saveConfig({ serverUrl: 'https://ai-hub.example.com' });
            mainWindow && mainWindow.loadURL('https://ai-hub.example.com');
          },
        },
        { type: 'separator' },
        {
          label: 'Automatisk valg ved opstart',
          click: async () => {
            saveConfig({ serverUrl: '' });
            const u = await resolveBestUrl();
            mainWindow && mainWindow.loadURL(u);
          },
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

async function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1360,
    height: 880,
    minWidth: 900,
    minHeight: 620,
    backgroundColor: '#13151b',
    title: 'AI CLI Hub · Server',
    titleBarStyle: process.platform === 'darwin' ? 'hiddenInset' : 'default',
    icon: path.join(__dirname, 'assets', 'icon.png'),
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });

  mainWindow.webContents.on('did-fail-load', () => {
    mainWindow.loadFile(path.join(__dirname, 'connect.html'));
  });

  const target = await resolveBestUrl();
  mainWindow.loadURL(target);
}

app.whenReady().then(() => {
  createMenu();
  createWindow();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

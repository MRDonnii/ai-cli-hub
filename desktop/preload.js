const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('aiHubDesktop', {
  saveServerUrl: (url) => ipcRenderer.invoke('save-server-url', url),
  getConfig: () => ipcRenderer.invoke('get-config'),
});

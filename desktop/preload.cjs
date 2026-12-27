const { contextBridge, ipcRenderer, webUtils } = require('electron')

const roleArg = process.argv.find((a) => a.startsWith('--ultron-role='))
const windowRole = roleArg ? roleArg.split('=')[1] : 'full'

const backendArg = process.argv.find((a) => a.startsWith('--ultron-backend='))
const backendUrl = backendArg ? backendArg.split('=')[1] : 'http://127.0.0.1:8765'

contextBridge.exposeInMainWorld('ultronDesktop', {
  isDesktop: true,
  backendUrl,
  windowRole,
  setMode: (mode) => ipcRenderer.invoke('ultron:set-mode', mode),
  getMode: () => ipcRenderer.invoke('ultron:get-mode'),
  getDisplays: () => ipcRenderer.invoke('ultron:get-displays'),
  applySettings: (settings) => ipcRenderer.invoke('ultron:apply-settings', settings),
  setIslandInteractive: (interactive, focusable = false) =>
    ipcRenderer.send('ultron:island-interactive', { interactive, focusable }),
  resizeIsland: (width, height) => ipcRenderer.send('ultron:island-resize', { width, height }),
  showNotification: (title, body) => ipcRenderer.send('ultron:notify', { title, body }),
  windowAction: (action) => ipcRenderer.send('ultron:window-action', action),
  // Native Windows File Drag-and-Drop & Clipboard
  getFilePath: (file) => {
    try {
      if (webUtils && typeof webUtils.getPathForFile === 'function') {
        return webUtils.getPathForFile(file)
      }
      return file && file.path ? file.path : ''
    } catch {
      return file && file.path ? file.path : ''
    }
  },
  startFileDrag: (filePaths) => ipcRenderer.send('ultron:start-drag', filePaths),
  readClipboard: () => ipcRenderer.invoke('ultron:read-clipboard'),
  openPath: (filePath) => ipcRenderer.invoke('ultron:open-path', filePath),
  showInFolder: (filePath) => ipcRenderer.send('ultron:show-in-folder', filePath),
  onModeChanged: (cb) => {
    const handler = (_ev, mode) => cb(mode)
    ipcRenderer.on('ultron:mode-changed', handler)
    return () => ipcRenderer.removeListener('ultron:mode-changed', handler)
  },
  onGlobalPTT: (cb) => {
    const handler = () => cb()
    ipcRenderer.on('ultron:global-ptt', handler)
    return () => ipcRenderer.removeListener('ultron:global-ptt', handler)
  },
  onSettingsSync: (cb) => {
    const handler = (_ev, settings) => cb(settings)
    ipcRenderer.on('ultron:settings-sync', handler)
    return () => ipcRenderer.removeListener('ultron:settings-sync', handler)
  },
  onWindowVisibility: (cb) => {
    const handler = (_ev, visible) => cb(visible)
    ipcRenderer.on('ultron:window-visibility', handler)
    return () => ipcRenderer.removeListener('ultron:window-visibility', handler)
  },
  onIslandBlur: (cb) => {
    const handler = () => cb()
    ipcRenderer.on('ultron:island-blur', handler)
    return () => ipcRenderer.removeListener('ultron:island-blur', handler)
  },
})

/**
 * ULTRON // JARVIS Standalone Windows 11 Desktop Application
 * - Native frameless Full ULTRON holographic window
 * - Transparent, borderless, always-on-top Dynamic Island overlay (multi-monitor & DPI aware)
 * - Hidden Background Mode with System Tray & Global Windows Shortcuts
 * - Managed JARVIS Python FastAPI backend lifecycle
 * - Win32 Fullscreen app auto-hide & native Windows 11 notifications
 */
const {
  app,
  BrowserWindow,
  Tray,
  Menu,
  nativeImage,
  screen,
  globalShortcut,
  ipcMain,
  Notification,
  clipboard,
  shell,
} = require('electron')
const path = require('path')
const fs = require('fs')
const os = require('os')
const http = require('http')
const { spawn, execFile } = require('child_process')

const BACKEND_HOST = process.env.JARVIS_HOST || '127.0.0.1'
const BACKEND_PORT = Number(process.env.JARVIS_PORT || 8765)
const BACKEND_URL = `http://${BACKEND_HOST}:${BACKEND_PORT}`

const ISLAND_MIN_WIDTH = 204
const ISLAND_MIN_HEIGHT = 22
const ISLAND_MAX_WIDTH = 520
const ISLAND_MAX_HEIGHT = 640
let islandWidth = ISLAND_MIN_WIDTH
let islandHeight = ISLAND_MIN_HEIGHT

let mainWindow = null
let islandWindow = null
let tray = null
let backendProc = null
let isQuitting = false
let currentMode = 'full' // 'full' | 'island' | 'hidden'
let fullscreenHidden = false
let fullscreenTimer = null

let desktopSettings = {
  dynamic_island_enabled: true,
  auto_minimize_enabled: true,
  idle_timeout_sec: 120,
  always_on_top: true,
  position: 'top-center',
  monitor_id: 'primary',
  animation_speed: 'normal',
  orb_appearance: 'ultron-cyan',
  transparency: 0.86,
  notifications_enabled: true,
  native_windows_notifications: true,
  fullscreen_auto_hide: true,
  launch_on_startup: false,
  minimize_to_tray: true,
}

// Ensure single instance on Windows
const gotLock = app.requestSingleInstanceLock()
if (!gotLock) {
  app.quit()
} else {
  app.on('second-instance', () => {
    setInterfaceMode('full')
  })
}

function resolveJarvisRoot() {
  const candidates = [
    process.env.JARVIS_ROOT,
    path.resolve(__dirname, '..'),
    path.resolve(process.execPath, '..', '..', '..', '..'),
    path.join(process.env.USERPROFILE || os.homedir(), 'jarvis'),
  ].filter(Boolean)

  for (const dir of candidates) {
    if (fs.existsSync(path.join(dir, 'backend', 'main.py'))) {
      return dir
    }
  }
  return path.resolve(__dirname, '..')
}

function resolveUiEntry(role) {
  const packagedUi = path.join(process.resourcesPath || '', 'ui', 'index.html')
  const localUi = path.resolve(__dirname, '..', 'frontend', 'dist', 'index.html')

  if (app.isPackaged && fs.existsSync(packagedUi)) {
    return { type: 'file', target: packagedUi, hash: role }
  }
  if (fs.existsSync(localUi)) {
    return { type: 'file', target: localUi, hash: role }
  }
  return { type: 'url', target: `${BACKEND_URL}/#${role}` }
}

function resolveAsset(filename) {
  const localPath = path.join(__dirname, 'assets', filename)
  if (fs.existsSync(localPath)) return localPath
  return path.join(process.resourcesPath || __dirname, 'assets', filename)
}

function resolveAppIcon() {
  return resolveAsset(process.platform === 'win32' ? 'ultron.ico' : 'ultron.png')
}

function httpGetJson(url, timeoutMs = 1500) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, { timeout: timeoutMs }, (res) => {
      let data = ''
      res.on('data', (chunk) => (data += chunk))
      res.on('end', () => {
        try {
          resolve(JSON.parse(data))
        } catch {
          resolve({ status: res.statusCode })
        }
      })
    })
    req.on('error', reject)
    req.on('timeout', () => {
      req.destroy()
      reject(new Error('timeout'))
    })
  })
}

async function isBackendAlive() {
  try {
    const res = await httpGetJson(`${BACKEND_URL}/api/health`, 1200)
    return res && res.status === 'online'
  } catch {
    return false
  }
}

async function ensureBackendRunning() {
  if (await isBackendAlive()) {
    return true
  }

  const jarvisRoot = resolveJarvisRoot()
  const isWin = process.platform === 'win32'
  const venvPython = isWin
    ? path.join(jarvisRoot, '.venv', 'Scripts', 'python.exe')
    : path.join(jarvisRoot, '.venv', 'bin', 'python')
  const pythonExe = fs.existsSync(venvPython) ? venvPython : (isWin ? 'python' : 'python3')

  backendProc = spawn(
    pythonExe,
    [
      '-m',
      'uvicorn',
      'backend.main:app',
      '--host',
      BACKEND_HOST,
      '--port',
      String(BACKEND_PORT),
    ],
    {
      cwd: jarvisRoot,
      windowsHide: true,
      stdio: 'ignore',
      detached: false,
    }
  )

  backendProc.on('exit', () => {
    backendProc = null
  })

  // Poll until FastAPI backend is accepting connections (up to 15s)
  for (let i = 0; i < 30; i++) {
    if (await isBackendAlive()) {
      return true
    }
    await new Promise((r) => setTimeout(r, 500))
  }
  return false
}

async function syncSettingsFromBackend() {
  try {
    const data = await httpGetJson(`${BACKEND_URL}/api/desktop/settings`, 2000)
    if (data && data.settings) {
      desktopSettings = { ...desktopSettings, ...data.settings }
      applyDesktopSettings(desktopSettings)
    }
  } catch {}
}

function getTargetDisplay() {
  const all = screen.getAllDisplays()
  if (desktopSettings.monitor_id && desktopSettings.monitor_id !== 'primary') {
    const match = all.find((d) => String(d.id) === String(desktopSettings.monitor_id))
    if (match) return match
  }
  return screen.getPrimaryDisplay()
}

function computeIslandBounds(w = islandWidth, h = islandHeight) {
  const display = getTargetDisplay()
  const bounds = display.bounds // True screen edges (y=0 sits flush against top bezel)
  const area = display.workArea // DPI-aware workArea for bottom-center taskbar clearance
  const width = Math.max(ISLAND_MIN_WIDTH, Math.min(ISLAND_MAX_WIDTH, Math.round(w)))
  const height = Math.max(ISLAND_MIN_HEIGHT, Math.min(ISLAND_MAX_HEIGHT, Math.round(h)))
  let x = Math.round(bounds.x + (bounds.width - width) / 2)
  let y = bounds.y

  switch (desktopSettings.position) {
    case 'top-left':
      x = bounds.x + 12
      y = bounds.y
      break
    case 'top-right':
      x = bounds.x + bounds.width - width - 12
      y = bounds.y
      break
    case 'bottom-center':
      x = Math.round(area.x + (area.width - width) / 2)
      y = area.y + area.height - height
      break
    case 'top-center':
    default:
      x = Math.round(bounds.x + (bounds.width - width) / 2)
      y = bounds.y
      break
  }

  return { x, y, width, height }
}

function positionIslandWindow(w = islandWidth, h = islandHeight) {
  if (!islandWindow || islandWindow.isDestroyed()) return
  const target = computeIslandBounds(w, h)
  islandWidth = target.width
  islandHeight = target.height
  const cur = islandWindow.getBounds()
  if (
    cur.x !== target.x ||
    cur.y !== target.y ||
    cur.width !== target.width ||
    cur.height !== target.height
  ) {
    islandWindow.setBounds(target, false)
  }
}

function loadWindowContent(win, role) {
  const entry = resolveUiEntry(role)
  if (entry.type === 'file') {
    win.loadFile(entry.target, { hash: entry.hash })
  } else {
    win.loadURL(entry.target)
  }
}

function createMainWindow() {
  const primary = screen.getPrimaryDisplay().workAreaSize
  const width = Math.min(1440, Math.round(primary.width * 0.9))
  const height = Math.min(900, Math.round(primary.height * 0.88))

  mainWindow = new BrowserWindow({
    width,
    height,
    minWidth: 1024,
    minHeight: 680,
    title: 'ULTRON // JARVIS OS',
    icon: resolveAppIcon(),
    frame: false,
    backgroundColor: '#030712',
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      additionalArguments: ['--ultron-role=full', `--ultron-backend=${BACKEND_URL}`],
    },
  })

  loadWindowContent(mainWindow, 'full')

  mainWindow.once('ready-to-show', () => {
    if (currentMode === 'full') {
      mainWindow.show()
      mainWindow.webContents.send('ultron:window-visibility', true)
    }
  })

  mainWindow.on('minimize', (ev) => {
    if (desktopSettings.dynamic_island_enabled) {
      ev.preventDefault()
      setInterfaceMode('island')
    }
  })

  mainWindow.on('close', (ev) => {
    if (!isQuitting && desktopSettings.minimize_to_tray) {
      ev.preventDefault()
      setInterfaceMode(desktopSettings.dynamic_island_enabled ? 'island' : 'hidden')
    }
  })
}

function createIslandWindow() {
  const initial = computeIslandBounds(ISLAND_MIN_WIDTH, ISLAND_MIN_HEIGHT)
  islandWindow = new BrowserWindow({
    x: initial.x,
    y: initial.y,
    width: initial.width,
    height: initial.height,
    title: '',
    icon: resolveAppIcon(),
    frame: false,
    transparent: true,
    alwaysOnTop: desktopSettings.always_on_top,
    skipTaskbar: true,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    hasShadow: false,
    focusable: true,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      additionalArguments: ['--ultron-role=island', `--ultron-backend=${BACKEND_URL}`],
    },
  })

  // Completely detach any Win32 menu bar and block HTML <title> from setting a Win32 caption
  islandWindow.removeMenu()
  islandWindow.on('page-title-updated', (ev) => {
    ev.preventDefault()
  })
  islandWindow.on('blur', () => {
    if (islandWindow && !islandWindow.isDestroyed()) {
      islandWindow.webContents.send('ultron:island-blur')
    }
  })

  if (desktopSettings.always_on_top) {
    islandWindow.setAlwaysOnTop(true, 'screen-saver')
  }
  islandWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: false })

  positionIslandWindow(ISLAND_MIN_WIDTH, ISLAND_MIN_HEIGHT)
  loadWindowContent(islandWindow, 'island')

  islandWindow.on('close', (ev) => {
    if (!isQuitting) {
      ev.preventDefault()
      islandWindow.hide()
    }
  })
}

function fadeWindow(win, fromOpacity, toOpacity, durationMs = 150, onDone) {
  if (!win || win.isDestroyed()) {
    if (onDone) onDone()
    return
  }
  const steps = 8
  const stepMs = Math.max(12, Math.round(durationMs / steps))
  let current = 0
  try {
    win.setOpacity(fromOpacity)
  } catch {}
  const timer = setInterval(() => {
    current += 1
    if (!win || win.isDestroyed()) {
      clearInterval(timer)
      if (onDone) onDone()
      return
    }
    const t = Math.min(1, current / steps)
    const eased = 1 - Math.pow(1 - t, 3)
    const val = fromOpacity + (toOpacity - fromOpacity) * eased
    try {
      win.setOpacity(Math.max(0, Math.min(1, val)))
    } catch {}
    if (current >= steps) {
      clearInterval(timer)
      if (onDone) onDone()
    }
  }, stepMs)
}

function setInterfaceMode(mode) {
  if (mode === 'island' && !desktopSettings.dynamic_island_enabled) {
    mode = 'hidden'
  }
  currentMode = mode
  fullscreenHidden = false

  if (mode === 'full') {
    if (islandWindow && !islandWindow.isDestroyed()) {
      // Never call setOpacity() on a transparent Windows 11 BrowserWindow (breaks DWM alpha on re-show)
      islandWindow.hide()
      islandWindow.webContents.send('ultron:window-visibility', false)
    }
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isMinimized()) mainWindow.restore()
      try {
        mainWindow.setOpacity(0)
      } catch {}
      mainWindow.show()
      mainWindow.focus()
      fadeWindow(mainWindow, 0, 1, 170)
      mainWindow.webContents.send('ultron:window-visibility', true)
      mainWindow.webContents.send('ultron:mode-changed', 'full')
    }
  } else if (mode === 'island') {
    if (mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible()) {
      fadeWindow(mainWindow, 1, 0, 140, () => {
        if (mainWindow && !mainWindow.isDestroyed() && currentMode === 'island') {
          mainWindow.hide()
          mainWindow.setOpacity(1)
          mainWindow.webContents.send('ultron:window-visibility', false)
        }
      })
    } else if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.hide()
      mainWindow.webContents.send('ultron:window-visibility', false)
    }
    if (islandWindow && !islandWindow.isDestroyed()) {
      positionIslandWindow(ISLAND_MIN_WIDTH, ISLAND_MIN_HEIGHT)
      // Show directly via showInactive() with NO setOpacity() so Windows 11 DWM keeps pure per-pixel alpha across repeated hide/show cycles
      islandWindow.showInactive()
      islandWindow.webContents.send('ultron:window-visibility', true)
      islandWindow.webContents.send('ultron:mode-changed', 'island')
    }
  } else {
    // hidden background mode
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.hide()
      mainWindow.webContents.send('ultron:window-visibility', false)
    }
    if (islandWindow && !islandWindow.isDestroyed()) {
      islandWindow.hide()
      islandWindow.webContents.send('ultron:window-visibility', false)
    }
  }

  refreshTrayMenu()
}

function applyDesktopSettings(newSettings) {
  desktopSettings = { ...desktopSettings, ...newSettings }

  if (islandWindow && !islandWindow.isDestroyed()) {
    islandWindow.setAlwaysOnTop(Boolean(desktopSettings.always_on_top), 'screen-saver')
    positionIslandWindow()
    islandWindow.webContents.send('ultron:settings-sync', desktopSettings)
    if (!desktopSettings.dynamic_island_enabled && currentMode === 'island') {
      setInterfaceMode('hidden')
    }
  }

  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('ultron:settings-sync', desktopSettings)
  }

  // Apply Windows auto-start registry setting safely (only when packaged or supported)
  try {
    app.setLoginItemSettings({
      openAtLogin: Boolean(desktopSettings.launch_on_startup),
      path: process.execPath,
    })
  } catch {}

  refreshTrayMenu()
}

function refreshTrayMenu() {
  if (!tray) return
  const modeLabel =
    currentMode === 'full'
      ? 'Full ULTRON'
      : currentMode === 'island'
      ? 'Dynamic Island'
      : 'Hidden Background'

  tray.setToolTip(`ULTRON // JARVIS OS (${modeLabel})`)
  const menu = Menu.buildFromTemplate([
    { label: `ULTRON — ${modeLabel}`, enabled: false },
    { type: 'separator' },
    {
      label: 'Open Full ULTRON (Ctrl+Alt+U)',
      type: 'radio',
      checked: currentMode === 'full',
      click: () => setInterfaceMode('full'),
    },
    {
      label: 'Dynamic Island Mode (Ctrl+Alt+I)',
      type: 'radio',
      checked: currentMode === 'island',
      enabled: Boolean(desktopSettings.dynamic_island_enabled),
      click: () => setInterfaceMode('island'),
    },
    {
      label: 'Hidden Background Mode (Ctrl+Alt+H)',
      type: 'radio',
      checked: currentMode === 'hidden',
      click: () => setInterfaceMode('hidden'),
    },
    { type: 'separator' },
    {
      label: 'Voice Push-to-Talk (Ctrl+Alt+Space)',
      click: () => triggerGlobalPTT(),
    },
    {
      label: 'Quit ULTRON & Stop JARVIS',
      click: () => {
        isQuitting = true
        app.quit()
      },
    },
  ])
  tray.setContextMenu(menu)
}

function createTray() {
  const iconPath = resolveAsset('tray.png')
  const icon = nativeImage.createFromPath(iconPath)
  tray = new Tray(icon)
  tray.on('click', () => {
    if (currentMode === 'full') {
      setInterfaceMode(desktopSettings.dynamic_island_enabled ? 'island' : 'hidden')
    } else {
      setInterfaceMode('full')
    }
  })
  refreshTrayMenu()
}

function triggerGlobalPTT() {
  if (currentMode === 'hidden' && desktopSettings.dynamic_island_enabled) {
    setInterfaceMode('island')
  }
  const target = currentMode === 'full' ? mainWindow : islandWindow
  if (target && !target.isDestroyed()) {
    target.webContents.send('ultron:global-ptt')
  }
}

function registerGlobalShortcuts() {
  globalShortcut.register('CommandOrControl+Alt+U', () => {
    setInterfaceMode(currentMode === 'full' ? 'island' : 'full')
  })
  globalShortcut.register('CommandOrControl+Alt+I', () => {
    if (desktopSettings.dynamic_island_enabled) {
      setInterfaceMode(currentMode === 'island' ? 'hidden' : 'island')
    }
  })
  globalShortcut.register('CommandOrControl+Alt+H', () => {
    setInterfaceMode('hidden')
  })
  globalShortcut.register('CommandOrControl+Alt+Space', () => {
    triggerGlobalPTT()
  })
}

function startFullscreenMonitor() {
  if (fullscreenTimer) clearInterval(fullscreenTimer)
  fullscreenTimer = setInterval(async () => {
    if (currentMode !== 'island' || !desktopSettings.fullscreen_auto_hide) {
      return
    }
    if (!islandWindow || islandWindow.isDestroyed()) return
    try {
      const status = await httpGetJson(`${BACKEND_URL}/api/desktop/fullscreen-status`, 1200)
      const isFs = Boolean(status && status.fullscreen)
      if (isFs && !fullscreenHidden) {
        fullscreenHidden = true
        islandWindow.hide()
        islandWindow.webContents.send('ultron:window-visibility', false)
      } else if (!isFs && fullscreenHidden) {
        fullscreenHidden = false
        positionIslandWindow()
        islandWindow.showInactive()
        islandWindow.webContents.send('ultron:window-visibility', true)
      }
    } catch {}
  }, 2500)
}

function registerIpcHandlers() {
  ipcMain.handle('ultron:set-mode', (_ev, mode) => {
    setInterfaceMode(mode)
  })
  ipcMain.handle('ultron:get-mode', () => currentMode)
  ipcMain.handle('ultron:get-displays', () => {
    const primaryId = screen.getPrimaryDisplay().id
    return screen.getAllDisplays().map((d, idx) => ({
      id: String(d.id),
      label: d.label || `Display ${idx + 1}`,
      primary: d.id === primaryId,
      width: d.bounds.width,
      height: d.bounds.height,
      scaleFactor: d.scaleFactor,
    }))
  })
  ipcMain.handle('ultron:apply-settings', (_ev, settings) => {
    applyDesktopSettings(settings)
  })
  ipcMain.on('ultron:island-interactive', (_ev, { interactive, focusable }) => {
    if (!islandWindow || islandWindow.isDestroyed()) return
    // Window bounds tightly wrap the Dynamic Island itself, so no setIgnoreMouseEvents
    // or setFocusable toggling is needed — only focus/blur for keyboard input.
    if (interactive && focusable) {
      if (!islandWindow.isFocused()) {
        islandWindow.focus()
      }
    } else if (!interactive) {
      if (islandWindow.isFocused()) {
        islandWindow.blur()
      }
    }
  })
  ipcMain.on('ultron:island-resize', (_ev, { width, height }) => {
    if (!islandWindow || islandWindow.isDestroyed()) return
    if (typeof width === 'number' && typeof height === 'number' && width > 0 && height > 0) {
      positionIslandWindow(width, height)
    }
  })
  ipcMain.on('ultron:notify', (_ev, { title, body }) => {
    if (!desktopSettings.native_windows_notifications) return
    if (Notification.isSupported()) {
      new Notification({
        title: title || 'ULTRON',
        body: body || '',
        icon: resolveAsset('ultron.png'),
      }).show()
    }
  })
  ipcMain.on('ultron:start-drag', (ev, filePaths) => {
    const valid = (Array.isArray(filePaths) ? filePaths : [filePaths]).filter(
      (p) => typeof p === 'string' && p.length > 0 && fs.existsSync(p)
    )
    if (valid.length === 0) return
    let dragIcon = nativeImage.createFromPath(resolveAsset('ultron.png'))
    if (dragIcon.isEmpty()) {
      dragIcon = nativeImage.createFromDataURL(
        'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAAL0lEQVR42u3OMQEAAAjDsIG/p2F4J6C2aJqZmZmZmZmZmZmZmZmZmZmZmZmZmd83K9wA+z5U4q4AAAAASUVORK5CYII='
      )
    } else {
      dragIcon = dragIcon.resize({ width: 32, height: 32 })
    }
    try {
      ev.sender.startDrag({
        file: valid[0],
        files: valid,
        icon: dragIcon,
      })
    } catch {}
  })
  ipcMain.handle('ultron:read-clipboard', async () => {
    // 1. Check native Windows CF_HDROP file list via PowerShell STA without modifying clipboard
    if (process.platform === 'win32') {
      const files = await new Promise((resolve) => {
        execFile(
          'powershell.exe',
          [
            '-NoProfile',
            '-STA',
            '-ExecutionPolicy',
            'Bypass',
            '-Command',
            'Add-Type -AssemblyName System.Windows.Forms; if ([System.Windows.Forms.Clipboard]::ContainsFileDropList()) { [System.Windows.Forms.Clipboard]::GetFileDropList() | ForEach-Object { Write-Output $_ } }',
          ],
          { timeout: 3000, windowsHide: true },
          (err, stdout) => {
            if (err || !stdout) return resolve([])
            const list = stdout
              .split(/\r?\n/)
              .map((s) => s.trim())
              .filter((s) => s.length > 0 && fs.existsSync(s))
            resolve(list)
          }
        )
      })
      if (files.length > 0) {
        return { kind: 'files', files }
      }
    }
    // 2. Check clipboard image
    const img = clipboard.readImage()
    if (img && !img.isEmpty()) {
      return { kind: 'image', imageDataUrl: img.toDataURL() }
    }
    // 3. Check clipboard text
    const text = clipboard.readText()
    if (text && text.trim()) {
      return { kind: 'text', text }
    }
    return { kind: 'empty' }
  })
  ipcMain.handle('ultron:open-path', async (_ev, filePath) => {
    if (typeof filePath !== 'string' || !fs.existsSync(filePath)) return { ok: false, error: 'Path not found' }
    const err = await shell.openPath(filePath)
    return { ok: !err, error: err || undefined }
  })
  ipcMain.on('ultron:show-in-folder', (_ev, filePath) => {
    if (typeof filePath === 'string' && fs.existsSync(filePath)) {
      shell.showItemInFolder(filePath)
    }
  })
  ipcMain.on('ultron:window-action', (_ev, action) => {
    if (!mainWindow || mainWindow.isDestroyed()) return
    if (action === 'to-island') setInterfaceMode('island')
    else if (action === 'hide') setInterfaceMode('hidden')
    else if (action === 'minimize') mainWindow.minimize()
    else if (action === 'maximize') {
      if (mainWindow.isMaximized()) mainWindow.unmaximize()
      else mainWindow.maximize()
    } else if (action === 'close') {
      if (desktopSettings.minimize_to_tray) {
        setInterfaceMode(desktopSettings.dynamic_island_enabled ? 'island' : 'hidden')
      } else {
        isQuitting = true
        app.quit()
      }
    }
  })
}

app.setAppUserModelId('com.jarvis.ultron.desktop')

app.whenReady().then(async () => {
  // Never attach default Electron application menus on Windows frameless windows
  Menu.setApplicationMenu(null)
  registerIpcHandlers()
  await ensureBackendRunning()
  await syncSettingsFromBackend()

  createMainWindow()
  createIslandWindow()
  createTray()
  registerGlobalShortcuts()
  startFullscreenMonitor()

  // Reposition Dynamic Island automatically if monitors or Windows DPI scaling change
  screen.on('display-metrics-changed', positionIslandWindow)
  screen.on('display-added', positionIslandWindow)
  screen.on('display-removed', positionIslandWindow)

  const startArg = process.argv.includes('--island') ? 'island' : process.argv.includes('--hidden') ? 'hidden' : 'full'
  setInterfaceMode(startArg)
})

app.on('will-quit', () => {
  globalShortcut.unregisterAll()
  if (fullscreenTimer) clearInterval(fullscreenTimer)
  if (backendProc && !backendProc.killed) {
    try {
      backendProc.kill()
    } catch {}
  }
})

app.on('window-all-closed', () => {
  // Keep running in System Tray / Background Mode unless explicitly quitting
  if (isQuitting) {
    app.quit()
  }
})

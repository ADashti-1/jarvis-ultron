import React, { useEffect, useState } from 'react'
import { Monitor, Play, RefreshCw, Camera, AppWindow } from 'lucide-react'
import { apiGet, apiPost } from '../api'

export const DesktopPanel: React.FC = () => {
  const [apps, setApps] = useState<any[]>([])
  const [search, setSearch] = useState('')
  const [windows, setWindows] = useState<any[]>([])
  const [activeWin, setActiveWin] = useState<any>(null)
  const [screenshot, setScreenshot] = useState<string | null>(null)
  const [statusMsg, setStatusMsg] = useState('')

  const loadApps = async (q = '') => {
    const res = await apiGet(`/api/apps${q ? `?q=${encodeURIComponent(q)}` : ''}`)
    setApps(res.apps || [])
  }

  const loadWindows = async () => {
    const res = await apiGet('/api/screen/windows')
    setActiveWin(res.active)
    setWindows(res.windows || [])
  }

  useEffect(() => {
    loadApps()
    loadWindows()
  }, [])

  const launchApp = async (query: string) => {
    setStatusMsg(`Launching "${query}"...`)
    const res = await apiPost('/api/apps/launch', { query })
    setStatusMsg(res.ok ? `Launched ${res.launched} (${res.type})` : `Error: ${res.error}`)
    loadApps(search)
  }

  const refreshApps = async () => {
    setStatusMsg('Scanning Windows Start Menu & Store apps...')
    const res = await apiPost('/api/apps/refresh')
    setStatusMsg(`Indexed ${res.indexed_entries} Windows apps & folders.`)
    loadApps(search)
  }

  const captureScreen = async () => {
    setStatusMsg('Capturing live Windows desktop...')
    const res = await apiGet('/api/screen/capture?include_base64=true')
    if (res.image_base64_jpeg) {
      setScreenshot(`data:image/jpeg;base64,${res.image_base64_jpeg}`)
      setStatusMsg(`Captured ${res.width}x${res.height} -> ${res.saved_path}`)
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <span className="hud-title">Windows Computer Control & App Launcher</span>
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="hud-btn" onClick={captureScreen}>
            <Camera size={13} /> Capture Screen
          </button>
          <button className="hud-btn" onClick={refreshApps}>
            <RefreshCw size={13} /> Rescan Apps
          </button>
        </div>
      </div>

      {statusMsg && (
        <div className="mono" style={{ fontSize: 11, color: '#00ffa3' }}>
          {statusMsg}
        </div>
      )}

      {/* Natural Language Launcher */}
      <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
        <div className="hud-title" style={{ marginBottom: 8 }}>
          Launch Application / Folder / Settings / URL
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <input
            className="hud-input"
            placeholder="e.g. Chrome, VS Code, Downloads, Bluetooth Settings, Spotify..."
            value={search}
            onChange={(e) => {
              setSearch(e.target.value)
              loadApps(e.target.value)
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && search.trim()) launchApp(search.trim())
            }}
          />
          <button className="hud-btn" onClick={() => search.trim() && launchApp(search.trim())}>
            <Play size={13} /> Launch
          </button>
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 10, maxHeight: 150, overflowY: 'auto' }}>
          {apps.slice(0, 24).map((app) => (
            <button
              key={app.id}
              className="hud-btn"
              style={{ fontSize: 11, padding: '4px 8px' }}
              onClick={() => launchApp(app.name)}
              title={`${app.app_type}: ${app.target}`}
            >
              {app.name}
              {app.launch_count > 0 && <span style={{ color: '#00ffa3' }}>·{app.launch_count}</span>}
            </button>
          ))}
        </div>
      </div>

      {/* Live Desktop Screenshot Preview */}
      {screenshot && (
        <div className="hud-panel" style={{ padding: 10, borderRadius: 8 }}>
          <div className="hud-title" style={{ marginBottom: 6 }}>
            Live Desktop Capture
          </div>
          <img
            src={screenshot}
            alt="Windows Desktop"
            style={{ width: '100%', borderRadius: 6, border: '1px solid rgba(0,229,255,0.25)' }}
          />
        </div>
      )}

      {/* Active Windows */}
      <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
          <span className="hud-title">
            <AppWindow size={12} style={{ verticalAlign: 'middle', marginRight: 5 }} />
            Active Windows ({windows.length})
          </span>
          <button className="hud-btn" style={{ padding: '3px 8px', fontSize: 11 }} onClick={loadWindows}>
            Refresh
          </button>
        </div>
        {activeWin?.name && (
          <div style={{ fontSize: 12, marginBottom: 8, color: '#00e5ff' }}>
            Foreground: <strong>{activeWin.name}</strong> (PID {activeWin.process_id})
          </div>
        )}
        <div style={{ maxHeight: 170, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 4 }}>
          {windows.map((w, idx) => (
            <div
              key={idx}
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                fontSize: 12,
                padding: '4px 6px',
                background: 'rgba(255,255,255,0.03)',
                borderRadius: 4,
              }}
            >
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: '75%' }}>
                <Monitor size={11} style={{ marginRight: 6, verticalAlign: 'middle' }} />
                {w.name}
              </span>
              <span className="mono" style={{ fontSize: 11, color: '#7aa2bd' }}>
                PID {w.process_id}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

import React, { useEffect, useState } from 'react'
import {
  Sparkles,
  Monitor,
  Bell,
  Clock,
  Layers,
  Power,
  EyeOff,
  Maximize2,
  Minimize2,
  Keyboard,
} from 'lucide-react'
import { apiGet, apiPost } from '../api'
import { DesktopSettings, DisplayInfo, InterfaceMode } from '../types'

interface DesktopSettingsPanelProps {
  settings: DesktopSettings
  onSettingsChange: (updated: DesktopSettings) => void
}

export const DesktopSettingsPanel: React.FC<DesktopSettingsPanelProps> = ({
  settings,
  onSettingsChange,
}) => {
  const [displays, setDisplays] = useState<DisplayInfo[]>([])
  const [saving, setSaving] = useState(false)
  const [statusMsg, setStatusMsg] = useState('')
  const isDesktop = Boolean(window.ultronDesktop?.isDesktop)

  useEffect(() => {
    if (window.ultronDesktop?.getDisplays) {
      window.ultronDesktop.getDisplays().then(setDisplays).catch(() => {})
    }
    apiGet('/api/desktop/settings')
      .then((res) => {
        if (res?.settings) onSettingsChange(res.settings)
      })
      .catch(() => {})
  }, [])

  const updateField = async <K extends keyof DesktopSettings>(
    key: K,
    value: DesktopSettings[K]
  ) => {
    const optimistic = { ...settings, [key]: value }
    onSettingsChange(optimistic)
    setSaving(true)
    try {
      const res = await apiPost('/api/desktop/settings', { [key]: value })
      const merged: DesktopSettings = res?.settings || optimistic
      onSettingsChange(merged)
      await window.ultronDesktop?.applySettings(merged)
      setStatusMsg('Saved & applied')
      window.setTimeout(() => setStatusMsg(''), 1800)
    } catch (e: any) {
      setStatusMsg(`Save failed: ${e.message}`)
    } finally {
      setSaving(false)
    }
  }

  const switchMode = (mode: InterfaceMode) => {
    if (window.ultronDesktop?.setMode) {
      window.ultronDesktop.setMode(mode)
    }
  }

  const toggleRow = (
    label: string,
    desc: string,
    key: keyof DesktopSettings
  ) => (
    <label
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 12,
        padding: '8px 10px',
        borderRadius: 8,
        background: 'rgba(3, 10, 22, 0.55)',
        border: '1px solid rgba(34, 211, 238, 0.14)',
        cursor: 'pointer',
      }}
    >
      <div>
        <div style={{ fontSize: 12, fontWeight: 600 }}>{label}</div>
        <div style={{ fontSize: 10.5, color: '#7aa2bd' }}>{desc}</div>
      </div>
      <input
        type="checkbox"
        checked={Boolean(settings[key])}
        onChange={(e) => updateField(key, e.target.checked as any)}
        style={{ width: 16, height: 16, accentColor: '#00e5ff' }}
      />
    </label>
  )

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Header */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <span className="hud-title">Native Desktop & Dynamic Island</span>
        <span className="mono" style={{ fontSize: 10, color: saving ? '#ffb703' : '#10b981' }}>
          {saving ? 'SAVING...' : statusMsg || (isDesktop ? 'NATIVE APP ACTIVE' : 'WEB PREVIEW')}
        </span>
      </div>

      {/* Mode Switcher */}
      <div
        style={{
          padding: 10,
          borderRadius: 8,
          background: 'rgba(0, 229, 255, 0.06)',
          border: '1px solid rgba(0, 229, 255, 0.22)',
        }}
      >
        <div className="mono" style={{ fontSize: 10, color: '#00e5ff', marginBottom: 8 }}>
          INTERFACE MODE SWITCHER
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 6 }}>
          <button
            className="hud-btn"
            style={{ justifyContent: 'center', fontSize: 11 }}
            onClick={() => switchMode('full')}
            disabled={!isDesktop}
          >
            <Maximize2 size={12} /> Full ULTRON
          </button>
          <button
            className="hud-btn"
            style={{ justifyContent: 'center', fontSize: 11, borderColor: '#00ffa3', color: '#00ffa3' }}
            onClick={() => switchMode('island')}
            disabled={!isDesktop || !settings.dynamic_island_enabled}
          >
            <Minimize2 size={12} /> Dynamic Island
          </button>
          <button
            className="hud-btn"
            style={{ justifyContent: 'center', fontSize: 11 }}
            onClick={() => switchMode('hidden')}
            disabled={!isDesktop}
          >
            <EyeOff size={12} /> Background
          </button>
        </div>
      </div>

      {/* Dynamic Island Core Toggles */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
        <div className="mono" style={{ fontSize: 10, color: '#7aa2bd', display: 'flex', alignItems: 'center', gap: 5 }}>
          <Sparkles size={11} /> DYNAMIC ISLAND BEHAVIOUR
        </div>
        {toggleRow(
          'Enable Dynamic Island',
          'Show floating smoked-glass pill when Full ULTRON is minimized',
          'dynamic_island_enabled'
        )}
        {toggleRow(
          'Automatic Minimisation',
          'Transition Full ULTRON into Dynamic Island after idle timeout',
          'auto_minimize_enabled'
        )}
        {toggleRow(
          'Always On Top',
          'Float Dynamic Island above Chrome, VS Code, Fusion 360, etc.',
          'always_on_top'
        )}
        {toggleRow(
          'Fullscreen Auto-Hide',
          'Automatically hide overlay during games or presentations',
          'fullscreen_auto_hide'
        )}
      </div>

      {/* Idle Timeout & Transparency Sliders */}
      <div
        style={{
          padding: 10,
          borderRadius: 8,
          background: 'rgba(3, 10, 22, 0.55)',
          border: '1px solid rgba(34, 211, 238, 0.14)',
          display: 'flex',
          flexDirection: 'column',
          gap: 10,
        }}
      >
        <div>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11.5, marginBottom: 4 }}>
            <span style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
              <Clock size={12} color="#00e5ff" /> Idle Timeout
            </span>
            <span className="mono" style={{ color: '#00e5ff' }}>{settings.idle_timeout_sec}s</span>
          </div>
          <input
            type="range"
            min={15}
            max={600}
            step={15}
            value={settings.idle_timeout_sec}
            onChange={(e) => updateField('idle_timeout_sec', Number(e.target.value))}
            style={{ width: '100%', accentColor: '#00e5ff' }}
          />
        </div>

        <div>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11.5, marginBottom: 4 }}>
            <span style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
              <Layers size={12} color="#00e5ff" /> Glass Opacity / Transparency
            </span>
            <span className="mono" style={{ color: '#00e5ff' }}>{Math.round(settings.transparency * 100)}%</span>
          </div>
          <input
            type="range"
            min={0.5}
            max={0.98}
            step={0.02}
            value={settings.transparency}
            onChange={(e) => updateField('transparency', Number(e.target.value))}
            style={{ width: '100%', accentColor: '#00e5ff' }}
          />
        </div>
      </div>

      {/* Position, Monitor, Animation Speed, Orb Appearance */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: '1fr 1fr',
          gap: 8,
        }}
      >
        <div>
          <label className="mono" style={{ fontSize: 10, color: '#7aa2bd', display: 'block', marginBottom: 4 }}>
            SCREEN POSITION
          </label>
          <select
            className="hud-input"
            style={{ fontSize: 11.5, padding: '6px 8px' }}
            value={settings.position}
            onChange={(e) => updateField('position', e.target.value as DesktopSettings['position'])}
          >
            <option value="top-center">Top Center</option>
            <option value="top-left">Top Left</option>
            <option value="top-right">Top Right</option>
            <option value="bottom-center">Bottom Center</option>
          </select>
        </div>

        <div>
          <label className="mono" style={{ fontSize: 10, color: '#7aa2bd', display: 'flex', alignItems: 'center', gap: 4, marginBottom: 4 }}>
            <Monitor size={10} /> TARGET MONITOR
          </label>
          <select
            className="hud-input"
            style={{ fontSize: 11.5, padding: '6px 8px' }}
            value={settings.monitor_id}
            onChange={(e) => updateField('monitor_id', e.target.value)}
          >
            <option value="primary">Primary Display</option>
            {displays.map((d) => (
              <option key={d.id} value={d.id}>
                {d.label} ({d.width}x{d.height} @ {Math.round(d.scaleFactor * 100)}%)
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="mono" style={{ fontSize: 10, color: '#7aa2bd', display: 'block', marginBottom: 4 }}>
            ANIMATION SPEED
          </label>
          <select
            className="hud-input"
            style={{ fontSize: 11.5, padding: '6px 8px' }}
            value={settings.animation_speed}
            onChange={(e) => updateField('animation_speed', e.target.value as DesktopSettings['animation_speed'])}
          >
            <option value="snappy">Snappy (180ms)</option>
            <option value="normal">Normal (320ms)</option>
            <option value="smooth">Smooth (480ms)</option>
          </select>
        </div>

        <div>
          <label className="mono" style={{ fontSize: 10, color: '#7aa2bd', display: 'block', marginBottom: 4 }}>
            ORB APPEARANCE
          </label>
          <select
            className="hud-input"
            style={{ fontSize: 11.5, padding: '6px 8px' }}
            value={settings.orb_appearance}
            onChange={(e) => updateField('orb_appearance', e.target.value as DesktopSettings['orb_appearance'])}
          >
            <option value="ultron-cyan">ULTRON Cyan</option>
            <option value="jarvis-gold">JARVIS Gold</option>
            <option value="crimson-core">Crimson Core</option>
            <option value="emerald-pulse">Emerald Pulse</option>
          </select>
        </div>
      </div>

      {/* Notifications & Windows Integration */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
        <div className="mono" style={{ fontSize: 10, color: '#7aa2bd', display: 'flex', alignItems: 'center', gap: 5 }}>
          <Bell size={11} /> NOTIFICATIONS & WINDOWS STARTUP
        </div>
        {toggleRow(
          'Island Live Activity Notifications',
          'Show live tool progress, downloads, emails & completions in the pill',
          'notifications_enabled'
        )}
        {toggleRow(
          'Native Windows 11 Toast Notifications',
          'Send Windows Action Center alerts for approvals & key events',
          'native_windows_notifications'
        )}
        {toggleRow(
          'Launch ULTRON on Windows Startup',
          'Automatically start JARVIS & ULTRON when signing into Windows',
          'launch_on_startup'
        )}
        {toggleRow(
          'Minimise to System Tray',
          'Closing the window keeps JARVIS running in the tray & Dynamic Island',
          'minimize_to_tray'
        )}
      </div>

      {/* Global Windows Keyboard Shortcuts */}
      <div
        style={{
          padding: 10,
          borderRadius: 8,
          background: 'rgba(3, 10, 22, 0.55)',
          border: '1px solid rgba(34, 211, 238, 0.14)',
        }}
      >
        <div className="mono" style={{ fontSize: 10, color: '#00e5ff', marginBottom: 6, display: 'flex', alignItems: 'center', gap: 5 }}>
          <Keyboard size={11} /> GLOBAL WINDOWS SHORTCUTS
        </div>
        <div className="mono" style={{ fontSize: 11, display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '4px 12px', color: '#cbd5e1' }}>
          <span style={{ color: '#00e5ff' }}>Ctrl + Alt + U</span>
          <span>Toggle Full ULTRON Interface</span>
          <span style={{ color: '#00ffa3' }}>Ctrl + Alt + I</span>
          <span>Toggle Dynamic Island Mode</span>
          <span style={{ color: '#ffb703' }}>Ctrl + Alt + H</span>
          <span>Hide to Background Tray</span>
          <span style={{ color: '#38bdf8' }}>Ctrl + Alt + Space</span>
          <span>Global Voice Push-to-Talk</span>
        </div>
      </div>

      <div className="mono" style={{ fontSize: 10, color: '#64748b', display: 'flex', alignItems: 'center', gap: 5 }}>
        <Power size={10} /> Background AI tasks & wake-word continue running even when UI is hidden.
      </div>
    </div>
  )
}

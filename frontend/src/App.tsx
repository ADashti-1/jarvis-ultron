import React, { useCallback, useEffect, useRef, useState } from 'react'
import {
  Mic,
  MicOff,
  Send,
  VolumeX,
  Cpu,
  Monitor,
  FolderOpen,
  ShieldCheck,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  Radio,
  Trash2,
  BatteryCharging,
  Wifi,
  WifiOff,
  Zap,
  Sparkles,
  Sliders,
  Minimize2,
  Maximize2,
  X,
  EyeOff,
  ListChecks,
} from 'lucide-react'
import { apiDelete, apiGet, apiPost, getWebSocketUrl } from './api'
import { AudioWaveform } from './components/AudioWaveform'
import { DesktopPanel } from './dashboard/DesktopPanel'
import { DesktopSettingsPanel } from './dashboard/DesktopSettingsPanel'
import { FilesEmailPanel } from './dashboard/FilesEmailPanel'
import { HardwarePanel } from './dashboard/HardwarePanel'
import { MemorySecurityPanel } from './dashboard/MemorySecurityPanel'
import { TaskManagerPanel } from './dashboard/TaskManagerPanel'
import { UltronOrb } from './hologram/UltronOrb'
import {
  AuditEntry,
  ChatMessageItem,
  ConfirmationItem,
  DesktopSettings,
  TaskItem,
  TelemetryData,
  UltronState,
  WorkflowPlan,
} from './types'

type ActiveTab = 'tasks' | 'hardware' | 'desktop' | 'files' | 'security' | 'island'

const DEFAULT_DESKTOP_SETTINGS: DesktopSettings = {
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

export const App: React.FC = () => {
  const [ultronState, setUltronState] = useState<UltronState>('idle')
  const [stateDetail, setStateDetail] = useState<string>('ALL SYSTEMS NOMINAL')
  const [audioLevel, setAudioLevel] = useState<number>(0)
  const [telemetry, setTelemetry] = useState<TelemetryData | null>(null)
  const [wsConnected, setWsConnected] = useState<boolean>(false)

  const [messages, setMessages] = useState<ChatMessageItem[]>([])
  const [input, setInput] = useState<string>('')
  const [speakReplies, setSpeakReplies] = useState<boolean>(false)
  const [sending, setSending] = useState<boolean>(false)

  const [modelsStatus, setModelsStatus] = useState<any>(null)
  const [selectedProvider, setSelectedProvider] = useState<string>('auto')
  const [wakeActive, setWakeActive] = useState<boolean>(false)

  const [leftOpen, setLeftOpen] = useState<boolean>(true)
  const [rightOpen, setRightOpen] = useState<boolean>(true)
  const [activeTab, setActiveTab] = useState<ActiveTab>('hardware')

  const [auditLogs, setAuditLogs] = useState<AuditEntry[]>([])
  const [tasks, setTasks] = useState<TaskItem[]>([])
  const [workflows, setWorkflows] = useState<WorkflowPlan[]>([])
  const [pendingConfirmations, setPendingConfirmations] = useState<ConfirmationItem[]>([])
  const [desktopSettings, setDesktopSettings] = useState<DesktopSettings>(DEFAULT_DESKTOP_SETTINGS)
  const [windowVisible, setWindowVisible] = useState<boolean>(true)
  const lastActivityRef = useRef<number>(Date.now())
  const isDesktopApp = Boolean(window.ultronDesktop?.isDesktop)

  const chatEndRef = useRef<HTMLDivElement>(null)

  const refreshModels = useCallback(async () => {
    try {
      const m = await apiGet('/api/models')
      setModelsStatus(m)
      setSelectedProvider(m?.config?.selected_provider || 'auto')
    } catch {}
  }, [])

  const loadInitial = useCallback(async () => {
    try {
      const [conv, aud, tsk, wfs, sec, voice, desk] = await Promise.all([
        apiGet('/api/conversations'),
        apiGet('/api/audit'),
        apiGet('/api/tasks'),
        apiGet('/api/workflows').catch(() => ({ workflows: [] })),
        apiGet('/api/security/permissions'),
        apiGet('/api/voice/status'),
        apiGet('/api/desktop/settings'),
      ])
      setMessages(conv.messages || [])
      setAuditLogs(aud.logs || [])
      setTasks(tsk.tasks || [])
      setWorkflows(wfs.workflows || [])
      setPendingConfirmations(sec.pending_confirmations || [])
      setWakeActive(Boolean(voice?.wake_listener_active))
      if (desk?.settings) {
        setDesktopSettings((prev) => ({ ...prev, ...desk.settings }))
        window.ultronDesktop?.applySettings(desk.settings)
      }
    } catch {}
    refreshModels()
  }, [refreshModels])

  useEffect(() => {
    loadInitial()
  }, [loadInitial])

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  // Real-time WebSocket connection to JARVIS backend
  useEffect(() => {
    let ws: WebSocket | null = null
    let reconnectTimer: number | undefined

    const connect = () => {
      ws = new WebSocket(getWebSocketUrl())
      ws.onopen = () => setWsConnected(true)
      ws.onclose = () => {
        setWsConnected(false)
        reconnectTimer = window.setTimeout(connect, 2500)
      }
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data)
          if (msg.type === 'state') {
            setUltronState(msg.state as UltronState)
            const d = msg.detail || {}
            if (d.tool) setStateDetail(`EXECUTING: ${d.tool}`)
            else if (d.goal) setStateDetail(`TASK: ${d.goal}`)
            else if (d.error) setStateDetail(`ERROR: ${d.error}`)
            else setStateDetail(String(msg.state).toUpperCase())
          } else if (msg.type === 'telemetry') {
            setTelemetry(msg.data)
          } else if (msg.type === 'audio_level') {
            setAudioLevel(Number(msg.level) || 0)
          } else if (msg.type === 'tool_audit') {
            setAuditLogs((prev) => [msg.entry, ...prev].slice(0, 80))
          } else if (msg.type === 'task_update') {
            setTasks((prev) => {
              const filtered = prev.filter((t) => t.id !== msg.task.id)
              return [msg.task, ...filtered].slice(0, 30)
            })
          } else if (msg.type === 'workflow_update' && msg.workflow) {
            setWorkflows((prev) => {
              const filtered = prev.filter((w) => w.id !== msg.workflow.id)
              return [msg.workflow, ...filtered].slice(0, 25)
            })
          } else if (msg.type === 'confirmation_request') {
            setPendingConfirmations((prev) => [msg.confirmation, ...prev])
          } else if (msg.type === 'confirmation_resolved') {
            setPendingConfirmations((prev) =>
              prev.filter((c) => c.id !== msg.confirmation.id)
            )
          } else if (msg.type === 'desktop_settings' && msg.settings) {
            setDesktopSettings((prev) => ({ ...prev, ...msg.settings }))
          }
        } catch {}
      }
    }

    connect()
    return () => {
      if (reconnectTimer) clearTimeout(reconnectTimer)
      ws?.close()
    }
  }, [])

  const sendMessage = async (textOverride?: string) => {
    const text = (textOverride ?? input).trim()
    if (!text || sending) return
    if (!textOverride) setInput('')
    setSending(true)
    const optimistic: ChatMessageItem = {
      id: `local-${Date.now()}`,
      role: 'user',
      content: text,
      created_at: new Date().toISOString(),
    }
    setMessages((prev) => [...prev, optimistic])
    try {
      const res = await apiPost('/api/chat', {
        message: text,
        provider: selectedProvider === 'auto' ? null : selectedProvider,
        speak_reply: speakReplies,
      })
      if (res.message) {
        setMessages((prev) => [...prev, res.message])
      }
    } catch (e: any) {
      setMessages((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          role: 'assistant',
          content: `Connection error: ${e.message}`,
          provider: 'system',
          created_at: new Date().toISOString(),
        },
      ])
    } finally {
      setSending(false)
    }
  }

  const handlePushToTalk = useCallback(async () => {
    if (ultronState === 'listening') return
    try {
      const res = await apiPost('/api/voice/listen?max_seconds=8')
      if (res.ok && res.text) {
        await sendMessage(res.text)
      }
    } catch {}
  }, [ultronState])

  // Global Push-to-Talk shortcut: Ctrl + Space (in-window) & Electron global IPC
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.ctrlKey && e.code === 'Space') {
        e.preventDefault()
        handlePushToTalk()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    const unsubPtt = window.ultronDesktop?.onGlobalPTT(() => handlePushToTalk())
    const unsubVis = window.ultronDesktop?.onWindowVisibility((vis) => {
      setWindowVisible(vis)
      if (vis) lastActivityRef.current = Date.now()
    })
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      unsubPtt?.()
      unsubVis?.()
    }
  }, [handlePushToTalk])

  // Automatic minimisation from Full ULTRON -> Dynamic Island after idle timeout
  useEffect(() => {
    if (!isDesktopApp) return
    const markActive = () => {
      lastActivityRef.current = Date.now()
    }
    window.addEventListener('mousemove', markActive, { passive: true })
    window.addEventListener('keydown', markActive, { passive: true })
    window.addEventListener('mousedown', markActive, { passive: true })
    window.addEventListener('wheel', markActive, { passive: true })

    const timer = window.setInterval(() => {
      if (!windowVisible) return
      if (!desktopSettings.auto_minimize_enabled || !desktopSettings.dynamic_island_enabled) return
      // Never auto-minimise during active interaction, pending approvals, errors, or active typing
      if (pendingConfirmations.length > 0) return
      if (ultronState === 'error' || ultronState === 'listening' || ultronState === 'speaking') return
      if (sending || input.trim().length > 0) return

      const idleMs = Date.now() - lastActivityRef.current
      if (idleMs >= desktopSettings.idle_timeout_sec * 1000) {
        window.ultronDesktop?.setMode('island')
      }
    }, 3000)

    return () => {
      window.clearInterval(timer)
      window.removeEventListener('mousemove', markActive)
      window.removeEventListener('keydown', markActive)
      window.removeEventListener('mousedown', markActive)
      window.removeEventListener('wheel', markActive)
    }
  }, [
    isDesktopApp,
    windowVisible,
    desktopSettings.auto_minimize_enabled,
    desktopSettings.dynamic_island_enabled,
    desktopSettings.idle_timeout_sec,
    pendingConfirmations.length,
    ultronState,
    sending,
    input,
  ])

  const toggleWakeWord = async () => {
    if (wakeActive) {
      await apiPost('/api/voice/wake/stop')
      setWakeActive(false)
    } else {
      const res = await apiPost('/api/voice/wake/start')
      if (res.ok) setWakeActive(true)
    }
  }

  const changeProvider = async (prov: string) => {
    setSelectedProvider(prov)
    await apiPost('/api/models/config', { selected_provider: prov })
    refreshModels()
  }

  const decideConfirmation = async (id: string, approved: boolean) => {
    await apiPost(`/api/security/confirmations/${id}`, { approved })
    setPendingConfirmations((prev) => prev.filter((c) => c.id !== id))
  }

  const stateBadgeColor: Record<UltronState, string> = {
    idle: '#00e5ff',
    listening: '#00ffa3',
    processing: '#ffb703',
    speaking: '#38bdf8',
    executing: '#ff4d4f',
    error: '#ef4444',
  }

  return (
    <div
      className="hud-grid"
      style={{
        width: '100vw',
        height: '100vh',
        display: 'flex',
        flexDirection: 'column',
        position: 'relative',
      }}
    >
      {/* TOP HUD BAR */}
      <header
        className="hud-panel electron-drag"
        style={{
          height: 52,
          padding: '0 16px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          zIndex: 20,
          borderTop: 'none',
          borderLeft: 'none',
          borderRight: 'none',
        }}
      >
        <div className="electron-no-drag" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <button
            className="hud-btn"
            style={{ padding: 6 }}
            onClick={() => setLeftOpen((v) => !v)}
            title="Toggle Command Console"
          >
            {leftOpen ? <PanelLeftClose size={15} /> : <PanelLeftOpen size={15} />}
          </button>
          <div>
            <div style={{ fontWeight: 800, letterSpacing: '0.22em', fontSize: 14, color: '#00e5ff' }}>
              ULTRON <span style={{ color: '#7aa2bd', fontWeight: 400 }}>// JARVIS OS</span>
            </div>
            <div className="mono" style={{ fontSize: 10, color: '#7aa2bd' }}>
              GALAXY BOOK5 PRO · INTEL CORE ULTRA 7 258V
            </div>
          </div>
          <span
            className="mono"
            style={{
              fontSize: 11,
              padding: '3px 9px',
              borderRadius: 999,
              border: `1px solid ${stateBadgeColor[ultronState]}`,
              color: stateBadgeColor[ultronState],
              background: 'rgba(0,0,0,0.4)',
            }}
          >
            ● {ultronState.toUpperCase()}
          </span>
        </div>

        {/* Live Telemetry Strip */}
        <div className="mono" style={{ display: 'flex', alignItems: 'center', gap: 14, fontSize: 11 }}>
          <span>
            CPU <strong style={{ color: '#00e5ff' }}>{telemetry?.cpu.percent ?? '—'}%</strong>
          </span>
          <span>
            RAM{' '}
            <strong style={{ color: '#38bdf8' }}>
              {telemetry ? `${telemetry.ram.used_gb}/${telemetry.ram.total_gb}G` : '—'}
            </strong>
          </span>
          <span style={{ color: telemetry?.npu.openvino_available ? '#10b981' : '#ffb703' }}>
            <Zap size={12} style={{ verticalAlign: 'middle', marginRight: 3 }} />
            NPU {telemetry?.npu.openvino_available ? 'READY' : 'OFFLINE'}
            {telemetry?.npu.percent !== null && telemetry?.npu.percent !== undefined
              ? ` (${telemetry.npu.percent}%)`
              : ''}
          </span>
          {telemetry?.battery?.percent !== null && telemetry?.battery?.percent !== undefined && (
            <span>
              <BatteryCharging size={12} style={{ verticalAlign: 'middle', marginRight: 3 }} />
              {telemetry.battery.percent}%
            </span>
          )}
          <span style={{ color: wsConnected ? '#10b981' : '#ef4444' }}>
            {wsConnected ? <Wifi size={13} /> : <WifiOff size={13} />}
          </span>
        </div>

        {/* Model Selector, Voice & Native Desktop Controls */}
        <div className="electron-no-drag" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <select
            className="hud-input mono"
            style={{ width: 155, padding: '5px 8px', fontSize: 11 }}
            value={selectedProvider}
            onChange={(e) => changeProvider(e.target.value)}
            title="AI Inference Routing Mode"
          >
            <option value="auto">AUTO (Local-First)</option>
            <option value="ollama">LOCAL: Ollama</option>
            <option value="openvino">LOCAL: OpenVINO</option>
            <option value="gemini" disabled={!modelsStatus?.config?.cloud_ai_enabled}>
              CLOUD: Gemini API
            </option>
          </select>

          <button
            className="hud-btn"
            style={{
              borderColor: wakeActive ? '#00ffa3' : undefined,
              color: wakeActive ? '#00ffa3' : undefined,
            }}
            onClick={toggleWakeWord}
            title='Toggle "Hey Jarvis" Wake Word Listener'
          >
            <Radio size={13} /> {wakeActive ? 'Wake ON' : 'Wake OFF'}
          </button>

          <button
            className="hud-btn"
            onClick={handlePushToTalk}
            title="Push-to-Talk (Ctrl + Space)"
          >
            {ultronState === 'listening' ? <MicOff size={13} color="#00ffa3" /> : <Mic size={13} />}
            PTT
          </button>

          {ultronState === 'speaking' && (
            <button
              className="hud-btn hud-btn-danger"
              onClick={() => apiPost('/api/voice/stop-speaking')}
              title="Interrupt Speech"
            >
              <VolumeX size={13} />
            </button>
          )}

          <button
            className="hud-btn"
            style={{ padding: 6 }}
            onClick={() => setRightOpen((v) => !v)}
            title="Toggle Diagnostics & Control Panels"
          >
            {rightOpen ? <PanelRightClose size={15} /> : <PanelRightOpen size={15} />}
          </button>

          {isDesktopApp && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginLeft: 4, paddingLeft: 8, borderLeft: '1px solid rgba(34,211,238,0.2)' }}>
              {desktopSettings.dynamic_island_enabled && (
                <button
                  className="hud-btn"
                  style={{ padding: '5px 8px', fontSize: 11, borderColor: '#00ffa3', color: '#00ffa3' }}
                  onClick={() => window.ultronDesktop?.windowAction('to-island')}
                  title="Minimize to Dynamic Island (Ctrl+Alt+I)"
                >
                  <Minimize2 size={13} /> Island
                </button>
              )}
              <button
                className="hud-btn"
                style={{ padding: 6 }}
                onClick={() => window.ultronDesktop?.windowAction('hide')}
                title="Hide to System Tray (Ctrl+Alt+H)"
              >
                <EyeOff size={13} />
              </button>
              <button
                className="hud-btn"
                style={{ padding: 6 }}
                onClick={() => window.ultronDesktop?.windowAction('maximize')}
                title="Maximize / Restore Window"
              >
                <Maximize2 size={13} />
              </button>
              <button
                className="hud-btn hud-btn-danger"
                style={{ padding: 6 }}
                onClick={() => window.ultronDesktop?.windowAction('close')}
                title="Close (Minimizes to Tray / Island)"
              >
                <X size={13} />
              </button>
            </div>
          )}
        </div>
      </header>

      {/* MAIN 3-COLUMN HOLOGRAPHIC WORKSPACE */}
      <main
        style={{
          flex: 1,
          display: 'flex',
          overflow: 'hidden',
          position: 'relative',
        }}
      >
        {/* LEFT EXPANDABLE PANEL: COMMAND & CONVERSATION CONSOLE */}
        {leftOpen && (
          <section
            className="hud-panel"
            style={{
              width: 390,
              minWidth: 320,
              display: 'flex',
              flexDirection: 'column',
              borderTop: 'none',
              borderBottom: 'none',
              borderLeft: 'none',
              zIndex: 10,
            }}
          >
            <div
              style={{
                padding: '10px 14px',
                borderBottom: '1px solid rgba(0,229,255,0.18)',
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
              }}
            >
              <span className="hud-title">Command & Dialogue Stream</span>
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <label style={{ fontSize: 11, color: '#7aa2bd', display: 'flex', alignItems: 'center', gap: 4 }}>
                  <input
                    type="checkbox"
                    checked={speakReplies}
                    onChange={(e) => setSpeakReplies(e.target.checked)}
                  />
                  Voice Reply
                </label>
                <button
                  className="hud-btn"
                  style={{ padding: '3px 6px' }}
                  onClick={async () => {
                    await apiDelete('/api/conversations')
                    setMessages([])
                  }}
                  title="Clear Conversation History"
                >
                  <Trash2 size={12} />
                </button>
              </div>
            </div>

            {/* Quick Command Chips */}
            <div
              style={{
                padding: '8px 12px',
                display: 'flex',
                gap: 6,
                flexWrap: 'wrap',
                borderBottom: '1px solid rgba(0,229,255,0.1)',
              }}
            >
              {[
                'Check NPU diagnostics',
                'Benchmark NPU',
                'Take a screenshot',
                'Open Downloads',
                'List windows',
              ].map((q) => (
                <button
                  key={q}
                  className="hud-btn"
                  style={{ fontSize: 10, padding: '3px 7px' }}
                  onClick={() => sendMessage(q)}
                >
                  <Sparkles size={10} /> {q}
                </button>
              ))}
            </div>

            {/* Conversation History */}
            <div
              style={{
                flex: 1,
                overflowY: 'auto',
                padding: 12,
                display: 'flex',
                flexDirection: 'column',
                gap: 10,
              }}
            >
              {messages.length === 0 && (
                <div style={{ color: '#7aa2bd', fontSize: 12, textAlign: 'center', marginTop: 40 }}>
                  ULTRON ready. Speak (<span className="mono">Ctrl+Space</span>) or enter a Windows command.
                </div>
              )}
              {messages.map((m) => (
                <div
                  key={m.id}
                  style={{
                    alignSelf: m.role === 'user' ? 'flex-end' : 'flex-start',
                    maxWidth: '92%',
                    padding: '9px 11px',
                    borderRadius: 8,
                    background:
                      m.role === 'user'
                        ? 'rgba(0, 229, 255, 0.14)'
                        : 'rgba(15, 23, 42, 0.85)',
                    border:
                      m.role === 'user'
                        ? '1px solid rgba(0, 229, 255, 0.35)'
                        : '1px solid rgba(148, 163, 184, 0.2)',
                    fontSize: 12.5,
                    lineHeight: 1.48,
                    whiteSpace: 'pre-wrap',
                  }}
                >
                  <div>{m.content}</div>
                  {m.role === 'assistant' && m.provider && (
                    <div className="mono" style={{ fontSize: 9.5, color: '#7aa2bd', marginTop: 6 }}>
                      {m.provider.toUpperCase()} · {m.model} {m.device ? `· ${m.device}` : ''}{' '}
                      {m.latency_ms ? `· ${Math.round(m.latency_ms)}ms` : ''}
                    </div>
                  )}
                </div>
              ))}
              <div ref={chatEndRef} />
            </div>

            {/* Command Input */}
            <div
              style={{
                padding: 10,
                borderTop: '1px solid rgba(0,229,255,0.18)',
                display: 'flex',
                gap: 8,
              }}
            >
              <input
                className="hud-input"
                placeholder="Issue command or ask JARVIS..."
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && sendMessage()}
              />
              <button className="hud-btn" onClick={() => sendMessage()} disabled={sending}>
                <Send size={14} />
              </button>
            </div>
          </section>
        )}

        {/* CENTER HOLOGRAPHIC STAGE: 3D THREE.JS ORB & AUDIO WAVEFORM */}
        <section
          style={{
            flex: 1,
            position: 'relative',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            minWidth: 260,
          }}
        >
          <div style={{ width: '100%', height: '100%', position: 'absolute', inset: 0 }}>
            <UltronOrb
              state={ultronState}
              audioLevel={audioLevel}
              paused={!windowVisible}
              appearance={desktopSettings.orb_appearance}
            />
          </div>

          {/* Bottom Center HUD Status & Waveform Overlay */}
          <div
            style={{
              position: 'absolute',
              bottom: 24,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              gap: 8,
              pointerEvents: 'none',
            }}
          >
            <div
              className="mono"
              style={{
                fontSize: 11,
                letterSpacing: '0.18em',
                color: stateBadgeColor[ultronState],
                textShadow: `0 0 12px ${stateBadgeColor[ultronState]}`,
              }}
            >
              {stateDetail}
            </div>
            <AudioWaveform state={ultronState} audioLevel={audioLevel} />
            <div className="mono" style={{ fontSize: 10, color: '#7aa2bd' }}>
              INFERENCE: {telemetry?.npu.active_inference_device || 'CPU'} · ACTIVE TASKS:{' '}
              {tasks.filter((t) => t.status === 'running').length}
            </div>
          </div>
        </section>

        {/* RIGHT EXPANDABLE PANEL: SUBSYSTEM CONTROL DECK */}
        {rightOpen && (
          <section
            className="hud-panel"
            style={{
              width: 470,
              minWidth: 360,
              display: 'flex',
              flexDirection: 'column',
              borderTop: 'none',
              borderBottom: 'none',
              borderRight: 'none',
              zIndex: 10,
            }}
          >
            {/* Subsystem Tabs */}
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(6, 1fr)',
                borderBottom: '1px solid rgba(0,229,255,0.2)',
              }}
            >
              {[
                { id: 'tasks', label: 'Tasks', icon: ListChecks },
                { id: 'hardware', label: 'NPU', icon: Cpu },
                { id: 'desktop', label: 'Desk', icon: Monitor },
                { id: 'files', label: 'Files', icon: FolderOpen },
                { id: 'security', label: 'Brain', icon: ShieldCheck },
                { id: 'island', label: 'Island', icon: Sliders },
              ].map((t) => {
                const Icon = t.icon
                const active = activeTab === t.id
                return (
                  <button
                    key={t.id}
                    onClick={() => setActiveTab(t.id as ActiveTab)}
                    style={{
                      background: active ? 'rgba(0, 229, 255, 0.14)' : 'transparent',
                      border: 'none',
                      borderBottom: active ? '2px solid #00e5ff' : '2px solid transparent',
                      color: active ? '#00e5ff' : '#7aa2bd',
                      padding: '11px 6px',
                      fontSize: 11,
                      fontWeight: 700,
                      cursor: 'pointer',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      gap: 5,
                    }}
                  >
                    <Icon size={13} /> {t.label}
                  </button>
                )
              })}
            </div>

            <div style={{ flex: 1, overflowY: 'auto', padding: 14 }}>
              {activeTab === 'tasks' && (
                <TaskManagerPanel workflows={workflows} onRefresh={loadInitial} />
              )}
              {activeTab === 'hardware' && <HardwarePanel />}
              {activeTab === 'desktop' && <DesktopPanel />}
              {activeTab === 'files' && <FilesEmailPanel />}
              {activeTab === 'security' && (
                <MemorySecurityPanel
                  auditLogs={auditLogs}
                  tasks={tasks}
                  onModelConfigChanged={refreshModels}
                />
              )}
              {activeTab === 'island' && (
                <DesktopSettingsPanel
                  settings={desktopSettings}
                  onSettingsChange={setDesktopSettings}
                />
              )}
            </div>
          </section>
        )}
      </main>

      {/* SECURITY CONFIRMATION MODAL */}
      {pendingConfirmations.length > 0 && (
        <div
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(3, 7, 18, 0.78)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 100,
          }}
        >
          <div
            className="hud-panel"
            style={{
              width: 460,
              padding: 20,
              borderRadius: 10,
              borderColor: '#ffb703',
            }}
          >
            <div className="hud-title" style={{ color: '#ffb703', marginBottom: 10 }}>
              SECURITY AUTHORIZATION REQUIRED
            </div>
            <div style={{ fontSize: 14, fontWeight: 700, marginBottom: 8 }}>
              {pendingConfirmations[0].summary}
            </div>
            <pre
              className="mono"
              style={{
                fontSize: 11,
                background: 'rgba(0,0,0,0.45)',
                padding: 10,
                borderRadius: 6,
                overflowX: 'auto',
                color: '#cbd5e1',
              }}
            >
              {JSON.stringify(pendingConfirmations[0].details, null, 2)}
            </pre>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 14 }}>
              <button
                className="hud-btn hud-btn-danger"
                onClick={() => decideConfirmation(pendingConfirmations[0].id, false)}
              >
                Reject
              </button>
              <button
                className="hud-btn"
                style={{ borderColor: '#10b981', color: '#10b981' }}
                onClick={() => decideConfirmation(pendingConfirmations[0].id, true)}
              >
                Approve Action
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

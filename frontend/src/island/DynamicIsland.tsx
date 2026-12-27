import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Mic,
  MicOff,
  Send,
  Maximize2,
  EyeOff,
  Square,
  Download,
  AppWindow,
  FolderCog,
  Mail,
  MailCheck,
  Pencil,
  Globe,
  ShieldAlert,
  CheckCircle2,
  AlertTriangle,
  Sparkles,
  X,
  Radio,
  VolumeX,
  Volume2,
  ChevronUp,
  FileText,
  Folder,
  Music,
  Play,
  Pause,
  SkipBack,
  SkipForward,
  Shuffle,
  Repeat,
  Trash2,
  GripVertical,
  ClipboardPaste,
  ExternalLink,
  BellRing,
  Camera,
  Video,
  ScanText,
  Copy,
} from 'lucide-react'
import { apiDelete, apiGet, apiPost, getWebSocketUrl } from '../api'
import { AudioWaveform } from '../components/AudioWaveform'
import { UltronOrb } from '../hologram/UltronOrb'
import {
  ActivityEvent,
  ConfirmationItem,
  DesktopSettings,
  DropQueueItem,
  ExtractedTextPreview,
  MediaState,
  PreparedEmailDraft,
  PriorityEmailAlert,
  ScreenRecordingStatus,
  ScreenshotPreview,
  TaskItem,
  UltronState,
  WorkflowPlan,
} from '../types'

interface IslandNotification {
  id: string
  kind: ActivityEvent['kind']
  title: string
  detail: string
  timestamp: number
}

type IslandVisualState = 'minimal' | 'compact' | 'expanded'

const DEFAULT_SETTINGS: DesktopSettings = {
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

const ANIM_DURATION_MS: Record<DesktopSettings['animation_speed'], number> = {
  snappy: 200,
  normal: 340,
  smooth: 500,
}

const STATE_ACCENT: Record<UltronState, string> = {
  idle: '#00e5ff',
  listening: '#00ffa3',
  processing: '#ffb703',
  speaking: '#38bdf8',
  executing: '#ff4d4f',
  error: '#ef4444',
}

export const DynamicIsland: React.FC = () => {
  const [ultronState, setUltronState] = useState<UltronState>('idle')
  const [stateDetail, setStateDetail] = useState<string>('ULTRON READY')
  const [audioLevel, setAudioLevel] = useState<number>(0)
  const [expanded, setExpanded] = useState<boolean>(false)
  const [hovered, setHovered] = useState<boolean>(false)
  const [visible, setVisible] = useState<boolean>(true)
  const [wsConnected, setWsConnected] = useState<boolean>(false)

  const [settings, setSettings] = useState<DesktopSettings>(DEFAULT_SETTINGS)
  const [input, setInput] = useState<string>('')
  const [sending, setSending] = useState<boolean>(false)
  const [lastReply, setLastReply] = useState<string>('')
  const [activeModel, setActiveModel] = useState<string>('AUTO (Local-First)')
  const [wakeActive, setWakeActive] = useState<boolean>(false)

  const [tasks, setTasks] = useState<TaskItem[]>([])
  const [activeWorkflow, setActiveWorkflow] = useState<WorkflowPlan | null>(null)
  const [pendingConfirmations, setPendingConfirmations] = useState<ConfirmationItem[]>([])
  const [preparedEmails, setPreparedEmails] = useState<PreparedEmailDraft[]>([])
  const [editingEmailId, setEditingEmailId] = useState<string | null>(null)
  const [editedEmailBody, setEditedEmailBody] = useState<string>('')
  const [emailActionBusy, setEmailActionBusy] = useState<boolean>(false)

  const [notifications, setNotifications] = useState<IslandNotification[]>([])
  const [flashActivity, setFlashActivity] = useState<IslandNotification | null>(null)

  const [fileQueue, setFileQueue] = useState<DropQueueItem[]>([])
  const [dragOver, setDragOver] = useState<boolean>(false)
  const [mediaState, setMediaState] = useState<MediaState>({ available: false, sessions: [], active: null })
  const [priorityAlerts, setPriorityAlerts] = useState<PriorityEmailAlert[]>([])
  const [recording, setRecording] = useState<ScreenRecordingStatus | null>(null)
  const [lastScreenshot, setLastScreenshot] = useState<ScreenshotPreview | null>(null)
  const [lastExtractedText, setLastExtractedText] = useState<ExtractedTextPreview | null>(null)
  const [captureBusy, setCaptureBusy] = useState<boolean>(false)

  const inputRef = useRef<HTMLInputElement>(null)
  const pillRef = useRef<HTMLDivElement>(null)
  const flashTimerRef = useRef<number | undefined>(undefined)
  const collapseTimerRef = useRef<number | undefined>(undefined)
  const lockExpandRef = useRef<boolean>(false)

  useEffect(() => {
    document.body.classList.add('island-mode')
    document.title = ''
    return () => document.body.classList.remove('island-mode')
  }, [])

  const loadBootstrap = useCallback(async () => {
    try {
      const [desk, models, sec, tsk, wfActive, voice, prep, fq, med, alerts, rec] = await Promise.all([
        apiGet('/api/desktop/settings'),
        apiGet('/api/models'),
        apiGet('/api/security/permissions'),
        apiGet('/api/tasks'),
        apiGet('/api/workflows/active').catch(() => ({ workflow: null })),
        apiGet('/api/voice/status'),
        apiGet('/api/email/prepared').catch(() => ({ drafts: [] })),
        apiGet('/api/files/queue').catch(() => ({ items: [] })),
        apiGet('/api/media/state').catch(() => ({ available: false, sessions: [], active: null })),
        apiGet('/api/email/monitor/alerts').catch(() => ({ alerts: [] })),
        apiGet('/api/recording/status').catch(() => null),
      ])
      if (desk?.settings) setSettings((prev) => ({ ...prev, ...desk.settings }))
      if (models?.config) {
        const prov = models.config.selected_provider || 'auto'
        const mod =
          prov === 'gemini'
            ? models.config.selected_gemini_model
            : models.config.selected_local_model
        setActiveModel(`${prov.toUpperCase()} · ${mod || 'Local'}`)
      }
      setPendingConfirmations(sec?.pending_confirmations || [])
      setTasks(tsk?.tasks || [])
      if (wfActive?.workflow) setActiveWorkflow(wfActive.workflow)
      setWakeActive(Boolean(voice?.wake_listener_active))
      const pendingDrafts = (prep?.drafts || []).filter(
        (d: PreparedEmailDraft) => d.status === 'awaiting_approval'
      )
      setPreparedEmails(pendingDrafts)
      setFileQueue(fq?.items || [])
      if (med) setMediaState(med)
      setPriorityAlerts(alerts?.alerts || [])
      if (rec) setRecording(rec)
    } catch {}
  }, [])

  useEffect(() => {
    loadBootstrap()
  }, [loadBootstrap])

  // Subscribe to Electron visibility, settings sync, and global PTT events
  useEffect(() => {
    const desk = window.ultronDesktop
    if (!desk) return
    const unsubVis = desk.onWindowVisibility((v) => {
      setVisible(v)
      if (!v) {
        setHovered(false)
        if (!lockExpandRef.current) {
          setExpanded(false)
        }
      }
    })
    const unsubSettings = desk.onSettingsSync((s) => setSettings((prev) => ({ ...prev, ...s })))
    const unsubPtt = desk.onGlobalPTT(() => {
      handlePushToTalk()
    })
    const unsubBlur = desk.onIslandBlur
      ? desk.onIslandBlur(() => {
          if (!lockExpandRef.current) {
            setExpanded(false)
          }
        })
      : () => {}
    return () => {
      unsubVis()
      unsubSettings()
      unsubPtt()
      unsubBlur()
    }
  }, [])

  // Real-time WebSocket stream from JARVIS backend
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
            const st = msg.state as UltronState
            setUltronState(st)
            const d = msg.detail || {}
            if (d.tool) setStateDetail(String(d.tool).replace(/_/g, ' '))
            else if (d.goal) setStateDetail(String(d.goal).slice(0, 48))
            else if (d.error) setStateDetail(String(d.error).slice(0, 48))
            else setStateDetail(st === 'idle' ? 'ULTRON READY' : st.toUpperCase())
          } else if (msg.type === 'audio_level') {
            setAudioLevel(Number(msg.level) || 0)
          } else if (msg.type === 'task_update' && msg.task) {
            setTasks((prev) => [msg.task, ...prev.filter((t) => t.id !== msg.task.id)].slice(0, 15))
          } else if (msg.type === 'workflow_update' && msg.workflow) {
            setActiveWorkflow(msg.workflow)
          } else if (msg.type === 'confirmation_request' && msg.confirmation) {
            setPendingConfirmations((prev) => [msg.confirmation, ...prev])
            setExpanded(true)
            window.ultronDesktop?.setIslandInteractive(true, true)
            if (settings.native_windows_notifications) {
              window.ultronDesktop?.showNotification(
                'ULTRON Approval Required',
                msg.confirmation.summary || 'Action requires your confirmation.'
              )
            }
          } else if (msg.type === 'confirmation_resolved' && msg.confirmation) {
            setPendingConfirmations((prev) => prev.filter((c) => c.id !== msg.confirmation.id))
          } else if (msg.type === 'email_approval_request' && msg.draft) {
            const draft = msg.draft as PreparedEmailDraft
            setPreparedEmails((prev) => [draft, ...prev.filter((d) => d.id !== draft.id)])
            setExpanded(true)
            window.ultronDesktop?.setIslandInteractive(true, true)
            if (settings.native_windows_notifications) {
              window.ultronDesktop?.showNotification(
                'Email Ready — Approval Required',
                `To: ${draft.to.join(', ') || 'Recipient'} | Subject: ${draft.subject || '(No subject)'}`
              )
            }
          } else if (msg.type === 'email_approval_resolved' && msg.draft) {
            setPreparedEmails((prev) => prev.filter((d) => d.id !== msg.draft.id))
            if (editingEmailId === msg.draft.id) setEditingEmailId(null)
          } else if (msg.type === 'desktop_settings' && msg.settings) {
            setSettings((prev) => ({ ...prev, ...msg.settings }))
          } else if (msg.type === 'file_queue_updated' && Array.isArray(msg.items)) {
            setFileQueue(msg.items)
          } else if (msg.type === 'media_state' && msg.media) {
            setMediaState(msg.media)
          } else if (msg.type === 'priority_email_alert' && msg.alert) {
            const alert = msg.alert as PriorityEmailAlert
            setPriorityAlerts((prev) => [alert, ...prev.filter((a) => a.id !== alert.id)].slice(0, 6))
            if (settings.native_windows_notifications) {
              window.ultronDesktop?.showNotification(
                `Important Email (${alert.urgency.toUpperCase()})`,
                alert.summary || `${alert.sender}: ${alert.subject}`
              )
            }
          } else if (msg.type === 'priority_email_dismissed' && msg.id) {
            setPriorityAlerts((prev) => prev.filter((a) => a.id !== msg.id))
          } else if (msg.type === 'recording_status' && msg.recording) {
            setRecording(msg.recording as ScreenRecordingStatus)
          } else if (msg.type === 'activity' && (msg.activity || msg.kind)) {
            const act = (msg.activity || msg) as ActivityEvent & { data?: Record<string, unknown> }
            const notif: IslandNotification = {
              id: act.id || `act-${Date.now()}`,
              kind: act.kind,
              title: act.title,
              detail: act.detail,
              timestamp: Date.now(),
            }
            if (act.kind === 'screenshot' && act.data) {
              setLastScreenshot({
                id: act.data.id as number | undefined,
                file_path: String(act.data.file_path || ''),
                filename: String(act.data.filename || 'screenshot.png'),
                window_title: String(act.data.window_title || ''),
                thumbnail_data_url: act.data.thumbnail_data_url as string | undefined,
              })
            } else if (act.kind === 'text_extract' && act.data) {
              setLastExtractedText({
                preview: String(act.data.preview || ''),
                source: String(act.data.source || ''),
                window: String(act.data.window || ''),
                copied_to_clipboard: Boolean(act.data.copied_to_clipboard),
              })
            }
            setNotifications((prev) => [notif, ...prev].slice(0, 6))
            setFlashActivity(notif)
            if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current)
            flashTimerRef.current = window.setTimeout(() => setFlashActivity(null), 2500)
          }
        } catch {}
      }
    }

    connect()
    return () => {
      if (reconnectTimer) window.clearTimeout(reconnectTimer)
      if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current)
      ws?.close()
    }
  }, [settings.native_windows_notifications, editingEmailId])

  const activeTask = useMemo(
    () => tasks.find((t) => t.status === 'running' || t.status === 'planning' || t.status === 'in_progress'),
    [tasks]
  )
  const isWorkflowRunning = Boolean(
    activeWorkflow &&
      (activeWorkflow.status === 'in_progress' ||
        activeWorkflow.status === 'planning' ||
        activeWorkflow.status === 'waiting_for_approval')
  )

  const activeEmailDraft = preparedEmails[0] || null
  const activePriorityAlert = priorityAlerts[0] || null
  const activeMedia = mediaState.active
  const hasApproval = pendingConfirmations.length > 0 || Boolean(activeEmailDraft)
  lockExpandRef.current = hasApproval || Boolean(editingEmailId) || dragOver
  const isBusy =
    ultronState !== 'idle' ||
    Boolean(activeTask) ||
    isWorkflowRunning ||
    Boolean(flashActivity) ||
    hasApproval ||
    dragOver ||
    Boolean(activeMedia?.is_playing) ||
    Boolean(activePriorityAlert) ||
    Boolean(recording?.is_recording)

  // Poll recording duration/file size every second while recording is active
  useEffect(() => {
    if (!recording?.is_recording) return
    const t = window.setInterval(() => {
      apiGet('/api/recording/status')
        .then((st) => {
          if (st) setRecording(st)
        })
        .catch(() => {})
    }, 1000)
    return () => window.clearInterval(t)
  }, [recording?.is_recording])

  const quickScreenshot = async () => {
    if (captureBusy) return
    setCaptureBusy(true)
    try {
      const res = await apiPost('/api/screenshots/capture', { mode: 'fullscreen' })
      if (res?.ok) {
        setLastScreenshot({
          id: res.id,
          file_path: res.file_path,
          filename: res.filename,
          window_title: res.window_title,
          thumbnail_data_url: res.thumbnail_data_url,
        })
      }
    } finally {
      setCaptureBusy(false)
    }
  }

  const quickExtractText = async () => {
    if (captureBusy) return
    setCaptureBusy(true)
    try {
      const res = await apiPost('/api/screen/extract-text', { mode: 'auto', copy_to_clipboard: true })
      if (res?.ok) {
        setLastExtractedText({
          preview: res.preview || '',
          source: res.source,
          window: res.window,
          copied_to_clipboard: Boolean(res.copied_to_clipboard),
        })
      }
    } finally {
      setCaptureBusy(false)
    }
  }

  const toggleRecording = async () => {
    if (captureBusy) return
    setCaptureBusy(true)
    try {
      if (recording?.is_recording) {
        await apiPost('/api/recording/stop')
        const st = await apiGet('/api/recording/status').catch(() => null)
        if (st) setRecording(st)
      } else {
        const st = await apiPost('/api/recording/start', { mode: 'fullscreen', fps: 15 })
        if (st) setRecording(st)
      }
    } finally {
      setCaptureBusy(false)
    }
  }

  const formatRecTime = (sec: number) => {
    const s = Math.max(0, Math.floor(sec || 0))
    const mm = String(Math.floor(s / 60)).padStart(2, '0')
    const ss = String(s % 60).padStart(2, '0')
    return `${mm}:${ss}`
  }

  // Determine the 3 distinct visual states: minimal line -> compact pill -> expanded panel
  const visualState: IslandVisualState = expanded || dragOver
    ? 'expanded'
    : isBusy
    ? 'compact'
    : 'minimal'

  // Dynamically sync native Electron window bounds tightly to the visible Dynamic Island pill/panel
  // so there is never an oversized transparent window over other apps.
  useEffect(() => {
    const syncWindowBounds = () => {
      const desk = window.ultronDesktop
      if (!desk?.resizeIsland) return
      if (visualState === 'minimal') {
        desk.resizeIsland(204, 22)
        return
      }
      if (visualState === 'compact') {
        const measuredH = pillRef.current ? Math.ceil(pillRef.current.offsetHeight) : 44
        desk.resizeIsland(344, Math.max(52, measuredH + 10))
        return
      }
      const measuredH = pillRef.current ? Math.ceil(pillRef.current.offsetHeight) : 260
      desk.resizeIsland(496, Math.min(640, Math.max(210, measuredH + 14)))
    }

    syncWindowBounds()
    const raf = window.requestAnimationFrame(syncWindowBounds)

    let ro: ResizeObserver | null = null
    if (pillRef.current && typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(() => syncWindowBounds())
      ro.observe(pillRef.current)
    }
    return () => {
      window.cancelAnimationFrame(raf)
      if (ro) ro.disconnect()
    }
  }, [visualState, expanded, dragOver, fileQueue.length, pendingConfirmations.length, preparedEmails.length, priorityAlerts.length, lastReply, lastScreenshot, lastExtractedText, recording?.is_recording])

  // Fast auto-collapse expanded panel back to minimal line after mouse leaves (never during approvals or typing)
  useEffect(() => {
    if (collapseTimerRef.current) window.clearTimeout(collapseTimerRef.current)
    if (
      expanded &&
      !hasApproval &&
      !hovered &&
      !input.trim() &&
      !editingEmailId &&
      !dragOver
    ) {
      collapseTimerRef.current = window.setTimeout(() => {
        setExpanded(false)
      }, 3200)
    }
    return () => {
      if (collapseTimerRef.current) window.clearTimeout(collapseTimerRef.current)
    }
  }, [expanded, hasApproval, hovered, input, editingEmailId, dragOver])

  // Focus input when expanded by user click
  useEffect(() => {
    if (expanded) {
      window.ultronDesktop?.setIslandInteractive(true, true)
      if (!activeEmailDraft) {
        const t = window.setTimeout(() => inputRef.current?.focus(), 100)
        return () => window.clearTimeout(t)
      }
    } else {
      window.ultronDesktop?.setIslandInteractive(false, false)
    }
  }, [expanded, activeEmailDraft])

  const handleSend = async (textOverride?: string) => {
    const text = (textOverride ?? input).trim()
    if (!text || sending) return
    if (!textOverride) setInput('')
    setSending(true)
    try {
      const res = await apiPost('/api/chat', { message: text, speak_reply: false })
      if (res?.message?.content) {
        setLastReply(String(res.message.content).slice(0, 320))
        if (res.message.provider) {
          setActiveModel(`${String(res.message.provider).toUpperCase()} · ${res.message.model || ''}`)
        }
      }
    } catch (e: any) {
      setLastReply(`Error: ${e.message}`)
    } finally {
      setSending(false)
    }
  }

  const handlePushToTalk = async () => {
    if (ultronState === 'listening') return
    try {
      const res = await apiPost('/api/voice/listen?max_seconds=8')
      if (res?.ok && res?.text) {
        await handleSend(res.text)
      }
    } catch {}
  }

  const toggleWake = async () => {
    if (wakeActive) {
      await apiPost('/api/voice/wake/stop')
      setWakeActive(false)
    } else {
      const res = await apiPost('/api/voice/wake/start')
      if (res?.ok) setWakeActive(true)
    }
  }

  const stopActiveTask = async () => {
    if (activeTask) {
      await apiPost(`/api/tasks/${activeTask.id}/cancel`)
    }
    if (ultronState === 'speaking') {
      await apiPost('/api/voice/stop-speaking')
    }
  }

  const decideConfirmation = async (id: string, approved: boolean) => {
    await apiPost(`/api/security/confirmations/${id}`, { approved })
    setPendingConfirmations((prev) => prev.filter((c) => c.id !== id))
  }

  const handleApproveSendEmail = async (draft: PreparedEmailDraft) => {
    setEmailActionBusy(true)
    try {
      const payload =
        editingEmailId === draft.id ? { edited_body: editedEmailBody } : {}
      const res = await apiPost(`/api/email/prepared/${draft.id}/send`, payload)
      if (res?.ok) {
        setPreparedEmails((prev) => prev.filter((d) => d.id !== draft.id))
        setEditingEmailId(null)
        setLastReply(`Email sent to ${draft.to.join(', ') || 'recipient'}.`)
      } else {
        setLastReply(`Could not send email: ${res?.error || 'Unknown error'}`)
      }
    } catch (e: any) {
      setLastReply(`Send failed: ${e.message}`)
    } finally {
      setEmailActionBusy(false)
    }
  }

  const handleCancelEmail = async (draft: PreparedEmailDraft) => {
    setEmailActionBusy(true)
    try {
      await apiPost(`/api/email/prepared/${draft.id}/cancel`, {})
      setPreparedEmails((prev) => prev.filter((d) => d.id !== draft.id))
      setEditingEmailId(null)
      setLastReply('Email send cancelled. Draft was NOT sent.')
    } finally {
      setEmailActionBusy(false)
    }
  }

  const openFullUltron = () => {
    setExpanded(false)
    window.ultronDesktop?.setMode('full')
  }

  const hideToBackground = () => {
    setExpanded(false)
    window.ultronDesktop?.setMode('hidden')
  }

  const dismissNotification = (id: string) => {
    setNotifications((prev) => prev.filter((n) => n.id !== id))
    if (flashActivity?.id === id) setFlashActivity(null)
  }

  const accent = hasApproval
    ? '#ffb703'
    : flashActivity?.kind === 'error' || ultronState === 'error'
    ? '#ef4444'
    : flashActivity?.kind === 'completed'
    ? '#10b981'
    : STATE_ACCENT[ultronState]

  const renderActivityIcon = (kind?: ActivityEvent['kind']) => {
    if (activeEmailDraft) return <MailCheck size={14} color="#ffb703" />
    if (pendingConfirmations.length > 0) return <ShieldAlert size={14} color="#ffb703" />
    if (ultronState === 'listening') return <Mic size={14} color="#00ffa3" />
    if (ultronState === 'error' || kind === 'error') return <AlertTriangle size={14} color="#ef4444" />
    switch (kind) {
      case 'browsing':
        return <Globe size={14} color="#00e5ff" />
      case 'searching_emails':
      case 'reading_emails':
        return <Mail size={14} color="#a78bfa" />
      case 'drafting_email':
        return <Pencil size={14} color="#ffb703" />
      case 'downloading':
        return <Download size={14} color="#38bdf8" />
      case 'opening_app':
        return <AppWindow size={14} color="#00e5ff" />
      case 'managing_files':
        return <FolderCog size={14} color="#38bdf8" />
      case 'completed':
        return <CheckCircle2 size={14} color="#10b981" />
      default:
        return <Sparkles size={13} color={accent} />
    }
  }

  const animMs = ANIM_DURATION_MS[settings.animation_speed] || 340
  const bgAlpha = Math.max(0.45, Math.min(0.98, settings.transparency))

  // Morph geometry across the 3 states:
  // minimal: 172px wide x 8px tall (subtle top line, lifts to 10px on hover)
  // compact: 326px wide x 42px tall
  // expanded: 476px wide x auto height
  const barWidth =
    visualState === 'expanded'
      ? 476
      : visualState === 'compact'
      ? 326
      : hovered
      ? 192
      : 172

  const barMinHeight =
    visualState === 'expanded'
      ? 190
      : visualState === 'compact'
      ? 42
      : hovered
      ? 10
      : 8

  const isBottomDocked = settings.position === 'bottom-center'
  const barRadius = isBottomDocked
    ? visualState === 'expanded'
      ? '20px 20px 0 0'
      : '12px 12px 0 0'
    : visualState === 'expanded'
    ? '0 0 22px 22px'
    : visualState === 'compact'
    ? '0 0 18px 18px'
    : '0 0 10px 10px'

  const compactLabel = activeEmailDraft
    ? 'EMAIL READY FOR APPROVAL'
    : pendingConfirmations.length > 0
    ? 'APPROVAL REQUIRED'
    : activePriorityAlert
    ? `IMPORTANT MAIL: ${activePriorityAlert.subject.slice(0, 22)}`
    : isWorkflowRunning && activeWorkflow
    ? `Task ${activeWorkflow.progress?.current_index || 1}/${activeWorkflow.tasks.length} · ${(activeWorkflow.progress?.current_description || activeWorkflow.goal).slice(0, 22)}`
    : activeTask
    ? activeTask.goal.slice(0, 28)
    : flashActivity && settings.notifications_enabled
    ? flashActivity.title
    : activeMedia?.is_playing
    ? `${activeMedia.title}${activeMedia.artist ? ` · ${activeMedia.artist}` : ''}`.slice(0, 32)
    : stateDetail

  const formatBytes = (n: number) => {
    if (n < 1024) return `${n} B`
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
    return `${(n / (1024 * 1024)).toFixed(1)} MB`
  }

  const formatTime = (sec: number) => {
    const s = Math.max(0, Math.floor(sec || 0))
    const m = Math.floor(s / 60)
    const r = s % 60
    return `${m}:${r < 10 ? '0' : ''}${r}`
  }

  const handleFilesDropped = async (e: React.DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    setDragOver(false)
    const files = Array.from(e.dataTransfer?.files || [])
    if (files.length === 0) return
    const paths: string[] = []
    for (const f of files) {
      const p = window.ultronDesktop?.getFilePath?.(f) || (f as unknown as { path?: string }).path || ''
      if (p) paths.push(p)
    }
    if (paths.length > 0) {
      const res = await apiPost('/api/files/queue/add', { paths, source: 'drag' })
      if (res?.items) setFileQueue(res.items)
      setExpanded(true)
    }
  }

  const handlePasteClipboard = useCallback(async () => {
    const desk = window.ultronDesktop
    if (desk?.readClipboard) {
      const clip = await desk.readClipboard()
      if (clip.kind === 'files' && clip.files && clip.files.length > 0) {
        const res = await apiPost('/api/files/queue/add', { paths: clip.files, source: 'paste' })
        if (res?.items) setFileQueue(res.items)
        setExpanded(true)
        return
      }
      if (clip.kind === 'image' && clip.imageDataUrl) {
        const res = await apiPost('/api/files/queue/paste-image', { image_b64: clip.imageDataUrl })
        if (res?.items) setFileQueue(res.items)
        setExpanded(true)
        return
      }
      if (clip.kind === 'text' && clip.text) {
        const res = await apiPost('/api/files/queue/paste-text', { text: clip.text })
        if (res?.items) setFileQueue(res.items)
        setExpanded(true)
        return
      }
    }
  }, [])

  // Support Ctrl+V anywhere in expanded island (when not typing in text input)
  useEffect(() => {
    if (!expanded) return
    const onKeyDown = (ev: KeyboardEvent) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 'v') {
        const tag = (document.activeElement?.tagName || '').toLowerCase()
        if (tag !== 'input' && tag !== 'textarea') {
          ev.preventDefault()
          handlePasteClipboard()
        }
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [expanded, handlePasteClipboard])

  const handleDragOutFile = (e: React.DragEvent, paths: string[]) => {
    e.preventDefault()
    window.ultronDesktop?.startFileDrag?.(paths)
  }

  const handleRemoveQueuedFile = async (id: string) => {
    const res = await apiDelete(`/api/files/queue/${id}`)
    if (res?.items) setFileQueue(res.items)
  }

  const handleClearQueue = async () => {
    await apiDelete('/api/files/queue')
    setFileQueue([])
  }

  const handleOpenFileInApp = async (filePath: string, appName?: string) => {
    const res = await apiPost('/api/files/open-in-app', { path: filePath, app_name: appName })
    if (!res?.ok && res?.error) setLastReply(res.error)
  }

  const handleMediaAction = async (action: string, seekSec?: number) => {
    const res = await apiPost('/api/media/control', {
      action,
      session_id: activeMedia?.session_id,
      seek_sec: seekSec,
    })
    if (res?.media) setMediaState(res.media)
  }

  const handleSelectMediaSession = async (sessionId: string) => {
    const res = await apiPost('/api/media/select-session', { session_id: sessionId })
    if (res?.media) setMediaState(res.media)
  }

  const handleDismissAlert = async (alertId: string) => {
    await apiPost(`/api/email/monitor/alerts/${encodeURIComponent(alertId)}/dismiss`)
    setPriorityAlerts((prev) => prev.filter((a) => a.id !== alertId))
  }

  const handleOpenAlertEmail = async (alert: PriorityEmailAlert) => {
    const url = alert.provider === 'outlook' ? 'https://outlook.office.com/mail/' : 'https://mail.google.com/mail/u/0/#inbox'
    await handleSend(`Open Chrome and go to ${url}`)
  }

  const handleSummariseAlert = async (alert: PriorityEmailAlert) => {
    await handleSend(`Summarise this important email from ${alert.sender} with subject "${alert.subject}": ${alert.snippet}`)
  }

  return (
    <div
      style={{
        width: '100vw',
        height: '100vh',
        display: 'flex',
        justifyContent: 'center',
        alignItems: settings.position === 'bottom-center' ? 'flex-end' : 'flex-start',
        padding: '0 12px',
        pointerEvents: 'none',
        userSelect: 'none',
      }}
    >
      {/* Generous invisible hit-area wrapper around the minimal top line so it is effortless to click/hover */}
      <div
        onMouseEnter={() => {
          setHovered(true)
        }}
        onMouseLeave={() => {
          setHovered(false)
          if (!expanded && !dragOver) {
            window.ultronDesktop?.setIslandInteractive(false, false)
          }
        }}
        onDragEnter={(e) => {
          e.preventDefault()
          setDragOver(true)
          setExpanded(true)
          window.ultronDesktop?.setIslandInteractive(true, true)
        }}
        onDragOver={(e) => {
          e.preventDefault()
          if (!dragOver) setDragOver(true)
        }}
        onDragLeave={(e) => {
          if (e.currentTarget === e.target) setDragOver(false)
        }}
        onDrop={handleFilesDropped}
        style={{
          pointerEvents: 'auto',
          padding: isBottomDocked
            ? visualState === 'minimal'
              ? '10px 6px 0'
              : '6px 4px 0'
            : visualState === 'minimal'
            ? '0 6px 10px'
            : '0 4px 6px',
          display: 'flex',
          justifyContent: 'center',
          alignItems: isBottomDocked ? 'flex-end' : 'flex-start',
        }}
      >
        <div
          ref={pillRef}
          onClick={() => {
            if (visualState === 'minimal') {
              setExpanded(true)
              window.ultronDesktop?.setIslandInteractive(true, true)
            }
          }}
          style={{
            width: barWidth,
            minHeight: barMinHeight,
            borderRadius: barRadius,
            background:
              visualState === 'minimal'
                ? `linear-gradient(90deg, rgba(6, 12, 24, ${Math.min(0.95, bgAlpha + 0.08)}) 0%, rgba(12, 22, 38, ${Math.min(
                    0.97,
                    bgAlpha + 0.1
                  )}) 50%, rgba(6, 12, 24, ${Math.min(0.95, bgAlpha + 0.08)}) 100%)`
                : `linear-gradient(160deg, rgba(10, 18, 34, ${Math.min(0.96, bgAlpha + 0.08)}) 0%, rgba(3, 7, 16, ${Math.min(
                    0.99,
                    bgAlpha + 0.12
                  )}) 100%)`,
            border:
              visualState === 'minimal'
                ? hovered
                  ? `1px solid rgba(0, 229, 255, 0.58)`
                  : `1px solid rgba(0, 229, 255, 0.28)`
                : `1px solid ${accent}66`,
            borderTop: isBottomDocked ? undefined : 'none',
            borderBottom: isBottomDocked ? 'none' : undefined,
            boxShadow:
              visualState === 'minimal'
                ? hovered
                  ? '0 2px 10px rgba(0, 0, 0, 0.55), 0 0 8px rgba(0, 229, 255, 0.3)'
                  : '0 1px 6px rgba(0, 0, 0, 0.45), 0 0 5px rgba(0, 229, 255, 0.16)'
                : `0 8px 24px rgba(0, 0, 0, 0.65), 0 0 16px ${accent}26, inset 0 1px 0 rgba(255, 255, 255, 0.14)`,
            opacity: visualState === 'minimal' ? (hovered ? 0.98 : 0.86) : 1,
            transition: `width ${animMs}ms cubic-bezier(0.22, 1.12, 0.36, 1), min-height ${animMs}ms cubic-bezier(0.22, 1.12, 0.36, 1), border-radius ${animMs}ms cubic-bezier(0.22, 1, 0.36, 1), opacity 200ms ease, border-color 200ms ease, box-shadow 200ms ease`,
            overflow: 'hidden',
            position: 'relative',
            color: '#e0f7ff',
            cursor: visualState === 'minimal' ? 'pointer' : 'default',
          }}
        >
          {/* STATE 1: IDLE — MINIMAL LINE */}
          {visualState === 'minimal' && (
            <div
              style={{
                width: '100%',
                height: hovered ? 10 : 8,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                position: 'relative',
                transition: 'height 200ms ease',
              }}
            >
              {/* Subtle cyan/crimson ambient edge glow */}
              <div
                style={{
                  position: 'absolute',
                  inset: 0,
                  background:
                    'linear-gradient(90deg, rgba(0,229,255,0.06) 0%, rgba(0,229,255,0.22) 38%, rgba(255,77,79,0.2) 62%, rgba(0,229,255,0.06) 100%)',
                  pointerEvents: 'none',
                }}
              />
              {/* Tiny animated centre indicator */}
              <div
                style={{
                  width: hovered ? 34 : 22,
                  height: 3,
                  borderRadius: 999,
                  background: wsConnected
                    ? 'linear-gradient(90deg, #00e5ff, #ff4d4f, #00e5ff)'
                    : '#ef4444',
                  boxShadow: wsConnected
                    ? '0 0 8px rgba(0, 229, 255, 0.75)'
                    : '0 0 8px rgba(239, 68, 68, 0.8)',
                  animation: 'ultronLineBreath 3.2s ease-in-out infinite',
                  transition: 'width 200ms ease',
                }}
              />
            </div>
          )}

          {/* STATE 2 & 3: COMPACT PILL HEADER & EXPANDED PANEL */}
          {visualState !== 'minimal' && (
            <>
              {/* Specular smoked-glass top reflection */}
              <div
                style={{
                  position: 'absolute',
                  top: 0,
                  left: '12%',
                  right: '12%',
                  height: 1,
                  background: `linear-gradient(90deg, transparent, ${accent}aa, rgba(255,255,255,0.5), ${accent}aa, transparent)`,
                  pointerEvents: 'none',
                }}
              />

              {/* COMPACT HEADER BAR (click to toggle expanded/collapsed) */}
              <div
                onClick={() => setExpanded((v) => !v)}
                style={{
                  height: 42,
                  padding: '0 12px 0 8px',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  cursor: 'pointer',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flex: 1 }}>
                  <div style={{ width: 30, height: 30, flexShrink: 0 }}>
                    <UltronOrb
                      state={ultronState}
                      audioLevel={audioLevel}
                      compact
                      paused={!visible}
                      appearance={settings.orb_appearance}
                    />
                  </div>

                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 6,
                        fontSize: 11.5,
                        fontWeight: 700,
                        letterSpacing: '0.07em',
                        color: accent,
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                    >
                      {renderActivityIcon(flashActivity?.kind)}
                      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        {expanded ? 'ULTRON // COMMAND ISLAND' : compactLabel}
                      </span>
                    </div>
                    {!expanded && (ultronState === 'listening' || ultronState === 'speaking') && (
                      <div style={{ marginTop: 2, height: 10, overflow: 'hidden' }}>
                        <AudioWaveform state={ultronState} audioLevel={audioLevel} />
                      </div>
                    )}
                  </div>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      handlePushToTalk()
                    }}
                    title="Voice Command (Ctrl+Alt+Space)"
                    style={{
                      background:
                        ultronState === 'listening' ? 'rgba(0,255,163,0.22)' : 'rgba(255,255,255,0.06)',
                      border: `1px solid ${ultronState === 'listening' ? '#00ffa3' : 'rgba(255,255,255,0.12)'}`,
                      color: ultronState === 'listening' ? '#00ffa3' : '#cbd5e1',
                      borderRadius: 999,
                      width: 26,
                      height: 26,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      cursor: 'pointer',
                    }}
                  >
                    {ultronState === 'listening' ? <MicOff size={12} /> : <Mic size={12} />}
                  </button>

                  <span
                    title={wsConnected ? 'JARVIS Backend Online' : 'Reconnecting...'}
                    style={{
                      width: 7,
                      height: 7,
                      borderRadius: '50%',
                      background: wsConnected ? accent : '#ef4444',
                      boxShadow: `0 0 8px ${wsConnected ? accent : '#ef4444'}`,
                    }}
                  />
                </div>
              </div>
            </>
          )}

          {/* STATE 3: EXPANDED INTERACTIVE PANEL */}
          {visualState === 'expanded' && (
            <div
              style={{
                padding: '4px 14px 14px',
                display: 'flex',
                flexDirection: 'column',
                gap: 10,
                borderTop: '1px solid rgba(255,255,255,0.08)',
                animation: `islandFadeIn ${Math.max(120, animMs - 60)}ms ease`,
              }}
            >
              {/* Status & Active Model Row */}
              <div
                className="mono"
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  fontSize: 10,
                  color: '#7aa2bd',
                  paddingTop: 6,
                }}
              >
                <span>MODEL: {activeModel}</span>
                <span style={{ color: accent }}>{ultronState.toUpperCase()}</span>
              </div>

              {/* Quick Screen Capture / OCR / Recording Bar */}
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <button
                  className="hud-btn"
                  disabled={captureBusy}
                  onClick={quickScreenshot}
                  style={{ flex: 1, justifyContent: 'center', padding: '5px 8px', fontSize: 10.5 }}
                  title="Capture full-screen screenshot"
                >
                  <Camera size={12} /> Screenshot
                </button>
                <button
                  className="hud-btn"
                  disabled={captureBusy}
                  onClick={quickExtractText}
                  style={{ flex: 1, justifyContent: 'center', padding: '5px 8px', fontSize: 10.5 }}
                  title="Extract visible screen text to clipboard"
                >
                  <ScanText size={12} /> Extract Text
                </button>
                <button
                  className={`hud-btn ${recording?.is_recording ? 'hud-btn-danger' : ''}`}
                  disabled={captureBusy}
                  onClick={toggleRecording}
                  style={{ flex: 1, justifyContent: 'center', padding: '5px 8px', fontSize: 10.5 }}
                  title={recording?.is_recording ? 'Stop screen recording' : 'Start screen recording'}
                >
                  <Video size={12} /> {recording?.is_recording ? `Stop ${formatRecTime(recording.duration_sec)}` : 'Record'}
                </button>
              </div>

              {/* Live Screen Recording Banner */}
              {recording?.is_recording && (
                <div
                  style={{
                    background: 'rgba(239, 68, 68, 0.14)',
                    border: '1px solid rgba(239, 68, 68, 0.5)',
                    borderRadius: 12,
                    padding: '7px 10px',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                    <span
                      style={{
                        width: 8,
                        height: 8,
                        borderRadius: '50%',
                        background: recording.paused ? '#ffb703' : '#ef4444',
                        boxShadow: '0 0 8px #ef4444',
                        flexShrink: 0,
                      }}
                    />
                    <div style={{ minWidth: 0 }}>
                      <div className="mono" style={{ fontSize: 11, fontWeight: 700, color: '#fecaca' }}>
                        {recording.paused ? 'PAUSED' : 'REC'} · {formatRecTime(recording.duration_sec)}
                      </div>
                      <div style={{ fontSize: 10, color: '#fca5a5', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {recording.target} · {((recording.file_size_bytes || 0) / (1024 * 1024)).toFixed(1)} MB
                      </div>
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: 5 }}>
                    <button
                      className="hud-btn"
                      style={{ padding: '4px 8px', fontSize: 10 }}
                      onClick={async () => {
                        const st = await apiPost(recording.paused ? '/api/recording/resume' : '/api/recording/pause')
                        if (st) setRecording(st)
                      }}
                    >
                      {recording.paused ? <Play size={10} /> : <Pause size={10} />}
                    </button>
                    <button
                      className="hud-btn hud-btn-danger"
                      style={{ padding: '4px 8px', fontSize: 10 }}
                      onClick={toggleRecording}
                    >
                      <Square size={10} /> Stop
                    </button>
                  </div>
                </div>
              )}

              {/* Latest Screenshot Preview Card */}
              {lastScreenshot && (
                <div
                  style={{
                    background: 'rgba(0, 229, 255, 0.08)',
                    border: '1px solid rgba(0, 229, 255, 0.32)',
                    borderRadius: 12,
                    padding: 8,
                    display: 'flex',
                    alignItems: 'center',
                    gap: 9,
                  }}
                >
                  {lastScreenshot.thumbnail_data_url && (
                    <img
                      src={lastScreenshot.thumbnail_data_url}
                      alt={lastScreenshot.filename}
                      style={{ width: 68, height: 42, objectFit: 'cover', borderRadius: 6, border: '1px solid rgba(0,229,255,0.35)' }}
                    />
                  )}
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 11, fontWeight: 600, color: '#e0f7ff', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {lastScreenshot.filename}
                    </div>
                    <div style={{ fontSize: 9.5, color: '#7aa2bd', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {lastScreenshot.window_title || 'Screenshot saved'}
                    </div>
                  </div>
                  <button
                    className="hud-btn"
                    style={{ padding: '4px 7px', fontSize: 10 }}
                    onClick={() => window.ultronDesktop?.openPath?.(lastScreenshot.file_path)}
                    title="Open screenshot"
                  >
                    <ExternalLink size={11} />
                  </button>
                  <button
                    className="hud-btn"
                    style={{ padding: '4px 6px', fontSize: 10 }}
                    onClick={() => setLastScreenshot(null)}
                    title="Dismiss preview"
                  >
                    <X size={11} />
                  </button>
                </div>
              )}

              {/* Latest Extracted Text Preview Card */}
              {lastExtractedText && (
                <div
                  style={{
                    background: 'rgba(16, 185, 129, 0.08)',
                    border: '1px solid rgba(16, 185, 129, 0.35)',
                    borderRadius: 12,
                    padding: 8,
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 4,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 10, color: '#6ee7b7' }}>
                    <span className="mono">
                      EXTRACTED ({lastExtractedText.source || 'OCR'}) {lastExtractedText.copied_to_clipboard ? '· COPIED' : ''}
                    </span>
                    <div style={{ display: 'flex', gap: 4 }}>
                      <button
                        className="hud-btn"
                        style={{ padding: '2px 6px', fontSize: 9.5 }}
                        onClick={() => navigator.clipboard?.writeText(lastExtractedText.preview)}
                      >
                        <Copy size={10} /> Copy
                      </button>
                      <button
                        className="hud-btn"
                        style={{ padding: '2px 5px', fontSize: 9.5 }}
                        onClick={() => setLastExtractedText(null)}
                      >
                        <X size={10} />
                      </button>
                    </div>
                  </div>
                  <div
                    style={{
                      fontSize: 10.5,
                      color: '#d1fae5',
                      maxHeight: 58,
                      overflowY: 'auto',
                      whiteSpace: 'pre-wrap',
                      lineHeight: 1.35,
                    }}
                  >
                    {lastExtractedText.preview}
                  </div>
                </div>
              )}

              {/* Live Waveform when Listening or Speaking */}
              {(ultronState === 'listening' || ultronState === 'speaking') && (
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                  <AudioWaveform state={ultronState} audioLevel={audioLevel} />
                  {ultronState === 'speaking' && (
                    <button
                      className="hud-btn hud-btn-danger"
                      style={{ padding: '4px 8px', fontSize: 10 }}
                      onClick={() => apiPost('/api/voice/stop-speaking')}
                    >
                      <VolumeX size={11} /> Stop
                    </button>
                  )}
                </div>
              )}

              {/* DEDICATED EMAIL APPROVAL PANEL (STOP-BEFORE-SEND GATE) */}
              {activeEmailDraft && (
                <div
                  style={{
                    background: 'rgba(255, 183, 3, 0.12)',
                    border: '1px solid rgba(255, 183, 3, 0.58)',
                    borderRadius: 14,
                    padding: 11,
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 6,
                  }}
                >
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      color: '#ffb703',
                      fontSize: 11,
                      fontWeight: 700,
                      letterSpacing: '0.06em',
                    }}
                  >
                    <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <MailCheck size={14} /> EMAIL READY — STOPPED BEFORE SEND
                    </span>
                    <span className="mono" style={{ fontSize: 9.5, color: '#fde68a' }}>
                      {activeEmailDraft.provider.toUpperCase()}
                    </span>
                  </div>

                  <div style={{ fontSize: 11.5, color: '#fef3c7', display: 'flex', flexDirection: 'column', gap: 2 }}>
                    <div>
                      <strong style={{ color: '#fcd34d' }}>To:</strong>{' '}
                      {activeEmailDraft.to.join(', ') || '(Current thread recipient)'}
                    </div>
                    <div>
                      <strong style={{ color: '#fcd34d' }}>Subject:</strong>{' '}
                      {activeEmailDraft.subject || '(Existing thread)'}
                    </div>
                  </div>

                  {editingEmailId === activeEmailDraft.id ? (
                    <textarea
                      className="hud-input"
                      rows={4}
                      style={{
                        borderRadius: 8,
                        fontSize: 11.5,
                        lineHeight: 1.4,
                        resize: 'vertical',
                        background: 'rgba(3, 8, 18, 0.92)',
                      }}
                      value={editedEmailBody}
                      onChange={(e) => setEditedEmailBody(e.target.value)}
                    />
                  ) : (
                    <div
                      style={{
                        background: 'rgba(3, 8, 18, 0.72)',
                        border: '1px solid rgba(255, 183, 3, 0.25)',
                        borderRadius: 8,
                        padding: '7px 9px',
                        fontSize: 11.5,
                        lineHeight: 1.42,
                        maxHeight: 96,
                        overflowY: 'auto',
                        whiteSpace: 'pre-wrap',
                        color: '#e2e8f0',
                      }}
                    >
                      {activeEmailDraft.body}
                    </div>
                  )}

                  <div style={{ display: 'flex', gap: 7, marginTop: 2 }}>
                    <button
                      className="hud-btn"
                      disabled={emailActionBusy}
                      style={{
                        flex: 1,
                        justifyContent: 'center',
                        borderColor: '#10b981',
                        background: 'rgba(16, 185, 129, 0.18)',
                        color: '#6ee7b7',
                        padding: '6px 8px',
                        fontSize: 11,
                      }}
                      onClick={() => handleApproveSendEmail(activeEmailDraft)}
                    >
                      <Send size={11} /> Send
                    </button>
                    <button
                      className="hud-btn"
                      disabled={emailActionBusy}
                      style={{
                        padding: '6px 10px',
                        fontSize: 11,
                      }}
                      onClick={() => {
                        if (editingEmailId === activeEmailDraft.id) {
                          setEditingEmailId(null)
                        } else {
                          setEditedEmailBody(activeEmailDraft.body)
                          setEditingEmailId(activeEmailDraft.id)
                        }
                      }}
                    >
                      <Pencil size={11} /> {editingEmailId === activeEmailDraft.id ? 'Done' : 'Edit'}
                    </button>
                    <button
                      className="hud-btn hud-btn-danger"
                      disabled={emailActionBusy}
                      style={{
                        padding: '6px 10px',
                        fontSize: 11,
                      }}
                      onClick={() => handleCancelEmail(activeEmailDraft)}
                    >
                      <X size={11} /> Cancel
                    </button>
                  </div>
                </div>
              )}

              {/* GENERAL SECURITY CONFIRMATION */}
              {pendingConfirmations.length > 0 && (
                <div
                  style={{
                    background: 'rgba(255, 183, 3, 0.14)',
                    border: '1px solid rgba(255, 183, 3, 0.55)',
                    borderRadius: 12,
                    padding: 10,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, color: '#ffb703', fontSize: 11, fontWeight: 700 }}>
                    <ShieldAlert size={14} /> APPROVAL REQUIRED
                  </div>
                  <div style={{ fontSize: 12, marginTop: 4, color: '#fef3c7' }}>
                    {pendingConfirmations[0].summary}
                  </div>
                  <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
                    <button
                      className="hud-btn"
                      style={{ flex: 1, justifyContent: 'center', borderColor: '#10b981', color: '#10b981', padding: '5px 8px', fontSize: 11 }}
                      onClick={() => decideConfirmation(pendingConfirmations[0].id, true)}
                    >
                      Approve
                    </button>
                    <button
                      className="hud-btn hud-btn-danger"
                      style={{ flex: 1, justifyContent: 'center', padding: '5px 8px', fontSize: 11 }}
                      onClick={() => decideConfirmation(pendingConfirmations[0].id, false)}
                    >
                      Reject
                    </button>
                  </div>
                </div>
              )}

              {/* LIVE MULTI-TASK ORCHESTRATOR */}
              {activeWorkflow && activeWorkflow.tasks && activeWorkflow.tasks.length > 0 && (
                <div
                  style={{
                    background: 'rgba(0, 229, 255, 0.08)',
                    border: '1px solid rgba(0, 229, 255, 0.28)',
                    borderRadius: 12,
                    padding: '8px 10px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 6,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div className="mono" style={{ fontSize: 10, color: '#00e5ff' }}>
                        TASK {activeWorkflow.progress?.current_index || 1} OF {activeWorkflow.tasks.length}
                        {activeWorkflow.progress?.current_description
                          ? ` — ${activeWorkflow.progress.current_description.slice(0, 34)}`
                          : ` · ${activeWorkflow.status.toUpperCase()}`}
                      </div>
                      <div
                        style={{
                          height: 3.5,
                          borderRadius: 99,
                          background: 'rgba(148,163,184,0.2)',
                          marginTop: 4,
                          overflow: 'hidden',
                        }}
                      >
                        <div
                          style={{
                            width: `${activeWorkflow.progress?.percent ?? 0}%`,
                            height: '100%',
                            background: 'linear-gradient(90deg, #00e5ff, #10b981)',
                            transition: 'width 0.25s ease',
                          }}
                        />
                      </div>
                    </div>
                    {isWorkflowRunning ? (
                      <button
                        className="hud-btn hud-btn-danger"
                        style={{ padding: '4px 8px', fontSize: 10, flexShrink: 0 }}
                        onClick={() => apiPost(`/api/workflows/${activeWorkflow.id}/cancel`)}
                        title="Stop Workflow"
                      >
                        <Square size={10} /> Stop
                      </button>
                    ) : (
                      <button
                        className="hud-btn"
                        style={{ padding: '3px 7px', fontSize: 9.5, flexShrink: 0 }}
                        onClick={() => setActiveWorkflow(null)}
                        title="Dismiss Completed Workflow"
                      >
                        <X size={10} />
                      </button>
                    )}
                  </div>
                  <div style={{ maxHeight: 112, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 3 }}>
                    {activeWorkflow.tasks.map((st) => {
                      const dotColor =
                        st.status === 'completed'
                          ? '#10b981'
                          : st.status === 'in_progress'
                          ? '#00e5ff'
                          : st.status === 'waiting_for_approval'
                          ? '#ffb703'
                          : st.status === 'failed'
                          ? '#ef4444'
                          : '#64748b'
                      return (
                        <div
                          key={st.id}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            gap: 6,
                            fontSize: 10.5,
                            color: st.status === 'skipped' ? '#64748b' : '#dbeafe',
                          }}
                        >
                          <div style={{ display: 'flex', alignItems: 'center', gap: 5, minWidth: 0, flex: 1 }}>
                            <span
                              style={{
                                width: 6,
                                height: 6,
                                borderRadius: '50%',
                                background: dotColor,
                                flexShrink: 0,
                              }}
                            />
                            <span
                              style={{
                                overflow: 'hidden',
                                textOverflow: 'ellipsis',
                                whiteSpace: 'nowrap',
                                textDecoration: st.status === 'skipped' ? 'line-through' : 'none',
                              }}
                            >
                              {st.order}. {st.description}
                            </span>
                          </div>
                          <span className="mono" style={{ fontSize: 9, color: dotColor, flexShrink: 0 }}>
                            {st.status.replace(/_/g, ' ')}
                          </span>
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}

              {/* FALLBACK SINGLE ACTIVE TASK PROGRESS + STOP CONTROL */}
              {!activeWorkflow && activeTask && (
                <div
                  style={{
                    background: 'rgba(0, 229, 255, 0.08)',
                    border: '1px solid rgba(0, 229, 255, 0.28)',
                    borderRadius: 12,
                    padding: '8px 10px',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                  }}
                >
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div className="mono" style={{ fontSize: 10, color: '#00e5ff' }}>
                      ACTIVE TASK · {activeTask.steps?.length || 0}/{Math.max(1, activeTask.plan?.length || 1)} STEPS
                    </div>
                    <div
                      style={{
                        fontSize: 12,
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                    >
                      {activeTask.goal}
                    </div>
                  </div>
                  <button
                    className="hud-btn hud-btn-danger"
                    style={{ padding: '4px 8px', fontSize: 10, flexShrink: 0 }}
                    onClick={stopActiveTask}
                    title="Stop Current Task"
                  >
                    <Square size={10} /> Stop
                  </button>
                </div>
              )}

              {/* LAST ASSISTANT REPLY */}
              {lastReply && (
                <div
                  style={{
                    background: 'rgba(15, 23, 42, 0.72)',
                    border: '1px solid rgba(148, 163, 184, 0.2)',
                    borderRadius: 10,
                    padding: '8px 10px',
                    fontSize: 11.5,
                    lineHeight: 1.42,
                    maxHeight: 92,
                    overflowY: 'auto',
                    color: '#dbeafe',
                  }}
                >
                  {lastReply}
                </div>
              )}

              {/* PRIORITY EMAIL NOTIFICATION CARD (INTELLIGENT EMAIL MONITOR) */}
              {activePriorityAlert && (
                <div
                  style={{
                    background: 'rgba(0, 229, 255, 0.08)',
                    border: `1px solid ${activePriorityAlert.urgency === 'high' ? 'rgba(255, 77, 79, 0.6)' : 'rgba(0, 229, 255, 0.42)'}`,
                    borderRadius: 12,
                    padding: '8px 10px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 5,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                    <span style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 10.5, fontWeight: 700, color: activePriorityAlert.urgency === 'high' ? '#ff6b6b' : '#00e5ff' }}>
                      <BellRing size={12} /> IMPORTANT EMAIL ({activePriorityAlert.urgency.toUpperCase()})
                    </span>
                    {activePriorityAlert.response_needed && (
                      <span style={{ fontSize: 9.5, padding: '1px 6px', borderRadius: 99, background: 'rgba(255,183,3,0.2)', color: '#ffb703', fontWeight: 700 }}>
                        ACTION REQUIRED
                      </span>
                    )}
                  </div>
                  <div style={{ fontSize: 11.5, fontWeight: 600, color: '#f8fafc', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {activePriorityAlert.subject}
                  </div>
                  <div style={{ fontSize: 10.5, color: '#94a3b8' }}>
                    From: {activePriorityAlert.sender} · <span style={{ color: '#38bdf8' }}>{activePriorityAlert.reason}</span>
                  </div>
                  <div style={{ fontSize: 11, color: '#cbd5e1', lineHeight: 1.35 }}>
                    {activePriorityAlert.summary}
                  </div>
                  <div style={{ display: 'flex', gap: 6, marginTop: 2 }}>
                    <button className="hud-btn" style={{ padding: '3px 8px', fontSize: 10 }} onClick={() => handleOpenAlertEmail(activePriorityAlert)}>
                      <ExternalLink size={10} /> Open
                    </button>
                    <button className="hud-btn" style={{ padding: '3px 8px', fontSize: 10 }} onClick={() => handleSummariseAlert(activePriorityAlert)}>
                      <Sparkles size={10} /> Summarise
                    </button>
                    <button className="hud-btn" style={{ padding: '3px 8px', fontSize: 10, marginLeft: 'auto' }} onClick={() => handleDismissAlert(activePriorityAlert.id)}>
                      <X size={10} /> Dismiss
                    </button>
                  </div>
                </div>
              )}

              {/* UNIVERSAL WINDOWS GSMTC MUSIC CONTROLLER */}
              {activeMedia && (
                <div
                  style={{
                    background: 'rgba(15, 23, 42, 0.78)',
                    border: '1px solid rgba(0, 229, 255, 0.24)',
                    borderRadius: 12,
                    padding: '8px 10px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 6,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 9 }}>
                    {activeMedia.thumbnail_b64 ? (
                      <img
                        src={`data:image/png;base64,${activeMedia.thumbnail_b64}`}
                        alt="Album Art"
                        style={{ width: 38, height: 38, borderRadius: 8, objectFit: 'cover', flexShrink: 0, border: '1px solid rgba(255,255,255,0.14)' }}
                      />
                    ) : (
                      <div style={{ width: 38, height: 38, borderRadius: 8, background: 'rgba(0,229,255,0.12)', display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}>
                        <Music size={16} color="#00e5ff" />
                      </div>
                    )}
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div style={{ fontSize: 11.5, fontWeight: 700, color: '#f1f5f9', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {activeMedia.title}
                      </div>
                      <div style={{ fontSize: 10, color: '#94a3b8', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {activeMedia.artist || activeMedia.app_name} · <span style={{ color: '#38bdf8' }}>{activeMedia.app_name}</span>
                      </div>
                    </div>
                    {mediaState.sessions.length > 1 && (
                      <select
                        value={activeMedia.session_id}
                        onChange={(e) => handleSelectMediaSession(e.target.value)}
                        style={{ background: 'rgba(2,6,23,0.9)', color: '#cbd5e1', border: '1px solid rgba(255,255,255,0.15)', borderRadius: 6, fontSize: 10, padding: '2px 5px' }}
                        title="Switch active media session"
                      >
                        {mediaState.sessions.map((s) => (
                          <option key={s.session_id} value={s.session_id}>
                            {s.app_name}
                          </option>
                        ))}
                      </select>
                    )}
                  </div>

                  {/* Interactive Seek Bar */}
                  {activeMedia.duration_sec > 0 && (
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 9.5, color: '#7aa2bd' }}>
                      <span>{formatTime(activeMedia.position_sec)}</span>
                      <input
                        type="range"
                        min={0}
                        max={Math.max(1, activeMedia.duration_sec)}
                        value={activeMedia.position_sec}
                        onChange={(e) => handleMediaAction('seek', Number(e.target.value))}
                        style={{ flex: 1, accentColor: '#00e5ff', height: 3, cursor: 'pointer' }}
                      />
                      <span>{formatTime(activeMedia.duration_sec)}</span>
                    </div>
                  )}

                  {/* Playback & Volume Controls */}
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 4 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                      <button className="hud-btn" style={{ padding: '3px 6px' }} onClick={() => handleMediaAction('toggle_shuffle')} title="Shuffle">
                        <Shuffle size={11} color={activeMedia.is_shuffle ? '#00ffa3' : '#94a3b8'} />
                      </button>
                      <button className="hud-btn" style={{ padding: '3px 6px' }} onClick={() => handleMediaAction('previous')} title="Previous">
                        <SkipBack size={12} />
                      </button>
                      <button
                        className="hud-btn"
                        style={{ padding: '3px 10px', borderColor: '#00e5ff', background: 'rgba(0,229,255,0.18)' }}
                        onClick={() => handleMediaAction('play_pause')}
                        title="Play / Pause"
                      >
                        {activeMedia.is_playing ? <Pause size={12} /> : <Play size={12} />}
                      </button>
                      <button className="hud-btn" style={{ padding: '3px 6px' }} onClick={() => handleMediaAction('next')} title="Next">
                        <SkipForward size={12} />
                      </button>
                      <button className="hud-btn" style={{ padding: '3px 6px' }} onClick={() => handleMediaAction('cycle_repeat')} title={`Repeat: ${activeMedia.repeat_mode}`}>
                        <Repeat size={11} color={activeMedia.repeat_mode !== 'None' ? '#00ffa3' : '#94a3b8'} />
                      </button>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                      <button className="hud-btn" style={{ padding: '2px 6px', fontSize: 10 }} onClick={() => handleMediaAction('volume_down')} title="Volume Down">−</button>
                      <button className="hud-btn" style={{ padding: '3px 5px' }} onClick={() => handleMediaAction('volume_mute')} title="Mute"><Volume2 size={11} /></button>
                      <button className="hud-btn" style={{ padding: '2px 6px', fontSize: 10 }} onClick={() => handleMediaAction('volume_up')} title="Volume Up">+</button>
                    </div>
                  </div>
                </div>
              )}

              {/* INTELLIGENT FILE DROP ZONE & NATIVE DRAG-OUT QUEUE */}
              <div
                style={{
                  background: dragOver ? 'rgba(0, 229, 255, 0.16)' : 'rgba(15, 23, 42, 0.55)',
                  border: `1px dashed ${dragOver ? '#00e5ff' : 'rgba(148, 163, 184, 0.28)'}`,
                  borderRadius: 12,
                  padding: '7px 9px',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 10, color: '#7aa2bd' }}>
                  <span>
                    {dragOver
                      ? 'DROP FILES OR FOLDERS INTO ULTRON'
                      : fileQueue.length > 0
                      ? `FILE QUEUE (${fileQueue.length}) — DRAG OUT TO ANY APP`
                      : 'DROP FILES HERE OR PRESS CTRL+V'}
                  </span>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button className="hud-btn" style={{ padding: '2px 6px', fontSize: 9.5 }} onClick={handlePasteClipboard} title="Paste files, image, or text from clipboard (Ctrl+V)">
                      <ClipboardPaste size={10} /> Paste
                    </button>
                    {fileQueue.length > 0 && (
                      <button className="hud-btn hud-btn-danger" style={{ padding: '2px 6px', fontSize: 9.5 }} onClick={handleClearQueue} title="Clear File Queue">
                        <Trash2 size={10} /> Clear
                      </button>
                    )}
                  </div>
                </div>

                {fileQueue.length > 0 && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 4, maxHeight: 110, overflowY: 'auto' }}>
                    {fileQueue.slice(0, 5).map((it) => (
                      <div
                        key={it.id}
                        draggable
                        onDragStart={(e) => handleDragOutFile(e, [it.path])}
                        title="Drag out into File Explorer, VS Code, Photoshop, or Fusion 360"
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: 7,
                          padding: '4px 6px',
                          borderRadius: 8,
                          background: 'rgba(255,255,255,0.04)',
                          border: '1px solid rgba(255,255,255,0.08)',
                          cursor: 'grab',
                        }}
                      >
                        <GripVertical size={11} color="#64748b" />
                        {it.thumbnail_b64 ? (
                          <img src={`data:image/png;base64,${it.thumbnail_b64}`} alt={it.name} style={{ width: 22, height: 22, borderRadius: 4, objectFit: 'cover' }} />
                        ) : it.is_dir ? (
                          <Folder size={13} color="#ffb703" />
                        ) : (
                          <FileText size={13} color="#00e5ff" />
                        )}
                        <div style={{ minWidth: 0, flex: 1 }}>
                          <div style={{ fontSize: 11, color: '#e2e8f0', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {it.name}
                          </div>
                          <div style={{ fontSize: 9.5, color: '#64748b' }}>
                            {it.category} · {formatBytes(it.size_bytes)}
                          </div>
                        </div>
                        <button className="hud-btn" style={{ padding: '2px 5px', fontSize: 9.5 }} onClick={() => handleOpenFileInApp(it.path, 'vscode')} title="Open in VS Code">
                          Code
                        </button>
                        <button className="hud-btn" style={{ padding: '2px 5px', fontSize: 9.5 }} onClick={() => handleSend(`Summarise or analyse "${it.path}"`)} title="Analyse with JARVIS">
                          AI
                        </button>
                        <button className="hud-btn" style={{ padding: '2px 4px' }} onClick={() => handleRemoveQueuedFile(it.id)} title="Remove">
                          <X size={10} />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* LIVE NOTIFICATIONS LIST */}
              {settings.notifications_enabled && notifications.length > 0 && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 5, maxHeight: 88, overflowY: 'auto' }}>
                  {notifications.slice(0, 3).map((n) => (
                    <div
                      key={n.id}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 8,
                        padding: '5px 8px',
                        borderRadius: 8,
                        background: 'rgba(255,255,255,0.04)',
                        border: '1px solid rgba(255,255,255,0.07)',
                        fontSize: 11,
                      }}
                    >
                      <div
                        onClick={openFullUltron}
                        style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flex: 1, cursor: 'pointer' }}
                      >
                        {renderActivityIcon(n.kind)}
                        <span style={{ fontWeight: 600, flexShrink: 0 }}>{n.title}:</span>
                        <span style={{ color: '#94a3b8', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {n.detail}
                        </span>
                      </div>
                      <button
                        onClick={() => dismissNotification(n.id)}
                        style={{ background: 'transparent', border: 'none', color: '#64748b', cursor: 'pointer', padding: 2 }}
                        title="Dismiss"
                      >
                        <X size={11} />
                      </button>
                    </div>
                  ))}
                </div>
              )}

              {/* COMMAND INPUT ROW */}
              <div style={{ display: 'flex', gap: 6 }}>
                <input
                  ref={inputRef}
                  className="hud-input"
                  style={{ borderRadius: 12, padding: '7px 11px', fontSize: 12 }}
                  placeholder="Ask JARVIS to operate Chrome, Gmail, VS Code, or files..."
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') handleSend()
                    if (e.key === 'Escape') setExpanded(false)
                  }}
                />
                <button
                  className="hud-btn"
                  style={{ borderRadius: 12, padding: '6px 10px' }}
                  onClick={() => handleSend()}
                  disabled={sending}
                  title="Send Command"
                >
                  <Send size={13} />
                </button>
              </div>

              {/* FOOTER ACTIONS */}
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button
                    className="hud-btn"
                    style={{
                      padding: '4px 8px',
                      fontSize: 10.5,
                      borderRadius: 10,
                      borderColor: wakeActive ? '#00ffa3' : undefined,
                      color: wakeActive ? '#00ffa3' : undefined,
                    }}
                    onClick={toggleWake}
                  >
                    <Radio size={11} /> {wakeActive ? 'Wake ON' : 'Wake OFF'}
                  </button>
                  <button
                    className="hud-btn"
                    style={{ padding: '4px 8px', fontSize: 10.5, borderRadius: 10 }}
                    onClick={() => setExpanded(false)}
                    title="Collapse to Minimal Line"
                  >
                    <ChevronUp size={11} /> Minimal
                  </button>
                </div>

                <div style={{ display: 'flex', gap: 6 }}>
                  <button
                    className="hud-btn"
                    style={{ padding: '4px 8px', fontSize: 10.5, borderRadius: 10 }}
                    onClick={hideToBackground}
                    title="Hide to Background Tray"
                  >
                    <EyeOff size={11} /> Hide
                  </button>
                  <button
                    className="hud-btn"
                    style={{
                      padding: '4px 10px',
                      fontSize: 10.5,
                      borderRadius: 10,
                      borderColor: '#00e5ff',
                      background: 'rgba(0,229,255,0.18)',
                    }}
                    onClick={openFullUltron}
                  >
                    <Maximize2 size={11} /> Full ULTRON
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

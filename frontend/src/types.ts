export type UltronState =
  | 'idle'
  | 'listening'
  | 'processing'
  | 'speaking'
  | 'executing'
  | 'error'

export interface TelemetryData {
  timestamp: number
  cpu: { percent: number; freq_mhz: number | null; cores: number }
  ram: { percent: number; used_gb: number; total_gb: number; available_gb: number }
  gpu: { openvino_available: boolean; devices: string[]; percent?: number | null }
  npu: {
    openvino_available: boolean
    devices: string[]
    active_inference_device: string
    last_latency_ms: number | null
    percent?: number | null
    note?: string
  }
  battery: { percent: number | null; plugged_in: boolean; secs_left: number | null }
  network: {
    connected: boolean
    active_interfaces: string[]
    bytes_sent_mb: number
    bytes_recv_mb: number
  }
  top_processes: { pid: number; name: string; memory_percent: number }[]
}

export interface ChatMessageItem {
  id: string
  role: 'user' | 'assistant' | 'system'
  content: string
  provider?: string
  model?: string
  device?: string
  latency_ms?: number
  created_at: string
}

export interface ConfirmationItem {
  id: string
  action: string
  category: string
  summary: string
  details: Record<string, unknown>
  status: string
  created_at: string
}

export interface AuditEntry {
  id: string
  tool_name: string
  category: string
  arguments: Record<string, unknown>
  status: string
  summary: string
  duration_ms: number
  created_at: string
}

export type SubTaskStatus =
  | 'pending'
  | 'in_progress'
  | 'waiting_for_information'
  | 'waiting_for_approval'
  | 'completed'
  | 'failed'
  | 'skipped'

export interface WorkflowSubTask {
  id: string
  order: number
  description: string
  instruction?: string
  tool: string
  arguments: Record<string, unknown>
  dependencies: string[]
  target_app: string
  expected_outcome?: string
  requires_approval?: boolean
  status: SubTaskStatus
  summary?: string
  error?: string
  skip_reason?: string
  attempts?: number
  verified?: boolean
  artifacts?: string[]
}

export interface WorkflowProgress {
  total: number
  completed: number
  failed: number
  skipped: number
  waiting_for_approval: number
  in_progress: number
  pending: number
  current_index: number
  current_description: string
  percent: number
}

export interface WorkflowPlan {
  id: string
  goal: string
  status: string
  tasks: WorkflowSubTask[]
  progress?: WorkflowProgress
  files_created?: string[]
  summary?: string
  error?: string
  provider?: string
  model?: string
  created_at: string
  updated_at?: string
}

export interface TaskItem {
  id: string
  goal: string
  status: string
  plan: { description: string; tool: string; arguments: Record<string, unknown> }[]
  steps: {
    index: number
    description: string
    tool: string
    status: string
    output?: unknown
  }[]
  tasks?: WorkflowSubTask[]
  progress?: WorkflowProgress
  files_created?: string[]
  result: string
  error: string
  provider: string
  model: string
  created_at: string
}

export interface MemoryItem {
  id: string
  category: string
  title: string
  content: string
  tags: string[]
  score?: number
  created_at: string
  updated_at: string
}

export type InterfaceMode = 'full' | 'island' | 'hidden'

export type OrbAppearance = 'ultron-cyan' | 'jarvis-gold' | 'crimson-core' | 'emerald-pulse'

export type IslandPosition = 'top-center' | 'top-left' | 'top-right' | 'bottom-center'

export type AnimationSpeed = 'snappy' | 'normal' | 'smooth'

export interface DesktopSettings {
  dynamic_island_enabled: boolean
  auto_minimize_enabled: boolean
  idle_timeout_sec: number
  always_on_top: boolean
  position: IslandPosition
  monitor_id: string
  animation_speed: AnimationSpeed
  orb_appearance: OrbAppearance
  transparency: number
  notifications_enabled: boolean
  native_windows_notifications: boolean
  fullscreen_auto_hide: boolean
  launch_on_startup: boolean
  minimize_to_tray: boolean
}

export interface ActivityEvent {
  id: string
  kind:
    | 'browsing'
    | 'searching_emails'
    | 'drafting_email'
    | 'downloading'
    | 'opening_app'
    | 'managing_files'
    | 'reading_emails'
    | 'waiting_approval'
    | 'completed'
    | 'error'
    | 'screenshot'
    | 'text_extract'
    | 'screen_control'
    | 'recording'
  tool: string
  status: string
  title: string
  detail: string
  duration_ms?: number
  created_at?: string
}

export interface ScreenRecordingStatus {
  state: 'idle' | 'recording' | 'paused'
  is_recording: boolean
  paused: boolean
  mode: string
  target: string
  fps: number
  width: number
  height: number
  duration_sec: number
  frames: number
  file_size_bytes: number
  output_path: string | null
  last_error?: string | null
}

export interface ScreenshotPreview {
  id?: number
  file_path: string
  filename: string
  window_title?: string
  thumbnail_data_url?: string
}

export interface ExtractedTextPreview {
  preview: string
  source?: string
  window?: string
  copied_to_clipboard?: boolean
}

export interface PreparedEmailDraft {
  id: string
  provider: string
  mode: 'reply' | 'compose' | 'forward' | 'api_draft'
  to: string[]
  subject: string
  body: string
  original_sender?: string
  original_snippet?: string
  status: 'awaiting_approval' | 'sent' | 'cancelled'
  verified_in_composer?: boolean
  created_at: string
}

export interface DropQueueItem {
  id: string
  name: string
  path: string
  is_dir: boolean
  size_bytes: number
  extension: string
  category: string
  mime_type: string
  thumbnail_b64?: string | null
  source: 'drag' | 'paste' | 'clipboard_image' | 'clipboard_text'
  added_at: number
}

export interface MediaSession {
  session_id: string
  app_name: string
  title: string
  artist: string
  album: string
  playback_status: string
  is_playing: boolean
  position_sec: number
  duration_sec: number
  progress_pct: number
  is_shuffle: boolean
  repeat_mode: string
  can_play_pause: boolean
  can_next: boolean
  can_previous: boolean
  can_seek: boolean
  thumbnail_b64?: string | null
  is_system_current?: boolean
}

export interface MediaState {
  available: boolean
  sessions: MediaSession[]
  active: MediaSession | null
  selected_session_id?: string | null
  spotify_api_configured?: boolean
  updated_at?: number
  error?: string
}

export interface PriorityEmailAlert {
  id: string
  message_id: string
  provider: string
  account: string
  sender: string
  subject: string
  snippet: string
  received_at: string
  score: number
  category: string
  reason: string
  summary: string
  urgency: 'high' | 'medium' | 'low'
  response_needed: boolean
  dismissed: boolean
  notified_at: number
}

export interface EmailMonitorSettings {
  enabled: boolean
  gmail_enabled: boolean
  outlook_enabled: boolean
  account_toggles: Record<string, boolean>
  poll_interval_sec: number
  sensitivity: 'low' | 'medium' | 'high'
  categories: {
    action_required: boolean
    university_ucl: boolean
    jobs_internships: boolean
    meetings_schedule: boolean
    financial_security: boolean
    frequent_contacts: boolean
    time_sensitive: boolean
  }
  quiet_hours_enabled: boolean
  quiet_hours_start: string
  quiet_hours_end: string
  morning_briefing_enabled: boolean
  morning_briefing_time: string
}

export interface DisplayInfo {
  id: string
  label: string
  primary: boolean
  width: number
  height: number
  scaleFactor: number
}

export interface UltronDesktopBridge {
  isDesktop: boolean
  backendUrl: string
  windowRole: 'full' | 'island'
  setMode: (mode: InterfaceMode) => Promise<void>
  getMode: () => Promise<InterfaceMode>
  getDisplays: () => Promise<DisplayInfo[]>
  applySettings: (settings: DesktopSettings) => Promise<void>
  setIslandInteractive: (interactive: boolean, focusable?: boolean) => void
  resizeIsland: (width: number, height: number) => void
  showNotification: (title: string, body: string) => void
  windowAction: (action: 'minimize' | 'maximize' | 'close' | 'to-island' | 'hide') => void
  getFilePath?: (file: File) => string
  startFileDrag?: (filePaths: string[]) => void
  readClipboard?: () => Promise<{ kind: 'files' | 'image' | 'text' | 'empty'; files?: string[]; imageDataUrl?: string; text?: string }>
  openPath?: (filePath: string) => Promise<{ ok: boolean; error?: string }>
  showInFolder?: (filePath: string) => void
  onModeChanged: (cb: (mode: InterfaceMode) => void) => () => void
  onGlobalPTT: (cb: () => void) => () => void
  onSettingsSync: (cb: (settings: DesktopSettings) => void) => () => void
  onWindowVisibility: (cb: (visible: boolean) => void) => () => void
  onIslandBlur?: (cb: () => void) => () => void
}

declare global {
  interface Window {
    ultronDesktop?: UltronDesktopBridge
  }
}

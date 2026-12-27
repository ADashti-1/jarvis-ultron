import React, { useState } from 'react'
import {
  CheckCircle2,
  Clock,
  AlertTriangle,
  ShieldAlert,
  SkipForward,
  Play,
  Square,
  RotateCcw,
  ArrowUpToLine,
  Plus,
  Loader2,
  FileText,
  HelpCircle,
} from 'lucide-react'
import { apiPost } from '../api'
import { SubTaskStatus, WorkflowPlan } from '../types'

interface Props {
  workflows: WorkflowPlan[]
  onRefresh: () => void
}

const STATUS_META: Record<
  SubTaskStatus,
  { label: string; color: string; bg: string; icon: React.ReactNode }
> = {
  pending: {
    label: 'Pending',
    color: '#94a3b8',
    bg: 'rgba(148,163,184,0.12)',
    icon: <Clock size={12} />,
  },
  in_progress: {
    label: 'In Progress',
    color: '#00e5ff',
    bg: 'rgba(0,229,255,0.16)',
    icon: <Loader2 size={12} className="spin" />,
  },
  waiting_for_information: {
    label: 'Waiting for Info',
    color: '#a78bfa',
    bg: 'rgba(167,139,250,0.16)',
    icon: <HelpCircle size={12} />,
  },
  waiting_for_approval: {
    label: 'Waiting for Approval',
    color: '#ffb703',
    bg: 'rgba(255,183,3,0.18)',
    icon: <ShieldAlert size={12} />,
  },
  completed: {
    label: 'Completed',
    color: '#10b981',
    bg: 'rgba(16,185,129,0.15)',
    icon: <CheckCircle2 size={12} />,
  },
  failed: {
    label: 'Failed',
    color: '#ef4444',
    bg: 'rgba(239,68,68,0.16)',
    icon: <AlertTriangle size={12} />,
  },
  skipped: {
    label: 'Skipped',
    color: '#64748b',
    bg: 'rgba(100,116,139,0.14)',
    icon: <SkipForward size={12} />,
  },
}

export const TaskManagerPanel: React.FC<Props> = ({ workflows, onRefresh }) => {
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [addInput, setAddInput] = useState<string>('')
  const [busy, setBusy] = useState<boolean>(false)

  const current: WorkflowPlan | undefined =
    workflows.find((w) => w.id === selectedId) || workflows[0]

  const mutate = async (
    workflowId: string,
    action: string,
    target = '',
    instruction = ''
  ) => {
    setBusy(true)
    try {
      await apiPost(`/api/workflows/${workflowId}/mutate`, {
        action,
        target,
        instruction,
      })
      onRefresh()
    } catch {
    } finally {
      setBusy(false)
    }
  }

  const stopAll = async () => {
    setBusy(true)
    try {
      await apiPost('/api/workflows/stop-all')
      onRefresh()
    } catch {
    } finally {
      setBusy(false)
    }
  }

  const handleAddTask = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!current || !addInput.trim() || busy) return
    const text = addInput.trim()
    setAddInput('')
    await mutate(
      current.id,
      current.status === 'in_progress' ? 'add' : 'add_and_run',
      '',
      text
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <div className="hud-title">LIVE TASK ORCHESTRATOR</div>
        <button
          className="hud-btn hud-btn-danger"
          style={{ padding: '4px 9px', fontSize: 11 }}
          disabled={busy}
          onClick={stopAll}
        >
          <Square size={11} /> Stop All
        </button>
      </div>

      {!current ? (
        <div
          className="hud-panel"
          style={{ padding: 14, borderRadius: 8, fontSize: 12, color: '#94a3b8' }}
        >
          No multi-task workflows yet. Try sending a multi-step command such as:
          <div className="mono" style={{ marginTop: 8, fontSize: 11, color: '#00e5ff' }}>
            "Open Chrome, go to Gmail and check my latest emails. Then open Google Drive, find my robotics project. Also open Spotify and play my workout playlist."
          </div>
        </div>
      ) : (
        <div className="hud-panel" style={{ padding: 12, borderRadius: 10 }}>
          {/* Workflow Header + Progress */}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
            <div style={{ minWidth: 0, flex: 1 }}>
              <div className="mono" style={{ fontSize: 10, color: '#00e5ff' }}>
                TASK {current.progress?.current_index || 1} OF{' '}
                {current.progress?.total || current.tasks.length} —{' '}
                {(current.progress?.current_description || current.status).toUpperCase()}
              </div>
              <div style={{ fontSize: 12.5, fontWeight: 600, marginTop: 3, color: '#f1f5f9' }}>
                {current.goal}
              </div>
            </div>
            <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
              {current.status !== 'in_progress' && (
                <button
                  className="hud-btn"
                  style={{ padding: '4px 8px', fontSize: 10 }}
                  disabled={busy}
                  onClick={() => mutate(current.id, 'resume')}
                  title="Continue where you left off"
                >
                  <Play size={10} /> Resume
                </button>
              )}
              {current.tasks.some((t) => t.status === 'failed') && (
                <button
                  className="hud-btn"
                  style={{ padding: '4px 8px', fontSize: 10, borderColor: '#ffb703', color: '#ffb703' }}
                  disabled={busy}
                  onClick={() => mutate(current.id, 'retry_failed')}
                  title="Retry failed tasks"
                >
                  <RotateCcw size={10} /> Retry Failed
                </button>
              )}
              {current.status === 'in_progress' && (
                <button
                  className="hud-btn hud-btn-danger"
                  style={{ padding: '4px 8px', fontSize: 10 }}
                  disabled={busy}
                  onClick={async () => {
                    await apiPost(`/api/workflows/${current.id}/cancel`)
                    onRefresh()
                  }}
                >
                  <Square size={10} /> Cancel
                </button>
              )}
            </div>
          </div>

          {/* Progress bar */}
          <div
            style={{
              height: 5,
              borderRadius: 99,
              background: 'rgba(148,163,184,0.18)',
              overflow: 'hidden',
              marginTop: 8,
              marginBottom: 10,
            }}
          >
            <div
              style={{
                width: `${current.progress?.percent ?? 0}%`,
                height: '100%',
                background:
                  current.status === 'failed'
                    ? '#ef4444'
                    : current.status === 'waiting_for_approval'
                    ? '#ffb703'
                    : 'linear-gradient(90deg, #00e5ff, #10b981)',
                transition: 'width 0.3s ease',
              }}
            />
          </div>

          {/* Subtasks List */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {current.tasks.map((st) => {
              const meta = STATUS_META[st.status] || STATUS_META.pending
              return (
                <div
                  key={st.id}
                  style={{
                    background: 'rgba(15, 23, 42, 0.72)',
                    border: `1px solid ${meta.color}44`,
                    borderRadius: 8,
                    padding: '7px 9px',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flex: 1 }}>
                      <span style={{ color: meta.color, display: 'inline-flex' }}>{meta.icon}</span>
                      <span className="mono" style={{ fontSize: 10, color: '#64748b' }}>
                        #{st.order}
                      </span>
                      <span
                        style={{
                          fontSize: 12,
                          color: st.status === 'skipped' ? '#64748b' : '#e2e8f0',
                          textDecoration: st.status === 'skipped' ? 'line-through' : 'none',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {st.description}
                      </span>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexShrink: 0 }}>
                      {st.target_app && (
                        <span
                          className="mono"
                          style={{
                            fontSize: 9.5,
                            padding: '1px 5px',
                            borderRadius: 4,
                            background: 'rgba(56,189,248,0.12)',
                            color: '#7dd3fc',
                          }}
                        >
                          {st.target_app}
                        </span>
                      )}
                      <span
                        className="mono"
                        style={{
                          fontSize: 9.5,
                          padding: '1px 6px',
                          borderRadius: 4,
                          background: meta.bg,
                          color: meta.color,
                        }}
                      >
                        {meta.label}
                      </span>
                      {st.status === 'pending' && (
                        <>
                          <button
                            className="hud-btn"
                            style={{ padding: '2px 5px', fontSize: 9 }}
                            disabled={busy}
                            onClick={() => mutate(current.id, 'move_to_front', st.id)}
                            title="Move to beginning of queue"
                          >
                            <ArrowUpToLine size={10} />
                          </button>
                          <button
                            className="hud-btn"
                            style={{ padding: '2px 5px', fontSize: 9 }}
                            disabled={busy}
                            onClick={() => mutate(current.id, 'skip', st.id)}
                            title="Skip this task"
                          >
                            <SkipForward size={10} />
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                  {(st.summary || st.error || st.skip_reason || st.dependencies?.length > 0) && (
                    <div style={{ marginTop: 4, fontSize: 10.5, color: '#94a3b8', display: 'flex', flexDirection: 'column', gap: 2 }}>
                      {st.dependencies?.length > 0 && (
                        <span className="mono" style={{ fontSize: 9.5, color: '#64748b' }}>
                          Depends on: {st.dependencies.join(', ')} · Tool: {st.tool}
                        </span>
                      )}
                      {st.summary && <span style={{ color: '#a7f3d0' }}>{st.summary}</span>}
                      {st.error && <span style={{ color: '#fca5a5' }}>Error: {st.error}</span>}
                      {st.skip_reason && <span style={{ color: '#94a3b8' }}>Skipped: {st.skip_reason}</span>}
                    </div>
                  )}
                </div>
              )
            })}
          </div>

          {/* Files Created */}
          {current.files_created && current.files_created.length > 0 && (
            <div style={{ marginTop: 10, paddingTop: 8, borderTop: '1px solid rgba(148,163,184,0.16)' }}>
              <div className="mono" style={{ fontSize: 10, color: '#10b981', marginBottom: 4 }}>
                FILES CREATED / MODIFIED
              </div>
              {current.files_created.map((fp) => (
                <div key={fp} className="mono" style={{ fontSize: 10.5, color: '#cbd5e1', display: 'flex', alignItems: 'center', gap: 5 }}>
                  <FileText size={11} color="#10b981" /> {fp}
                </div>
              ))}
            </div>
          )}

          {/* Add task mid-flight */}
          <form onSubmit={handleAddTask} style={{ display: 'flex', gap: 6, marginTop: 10 }}>
            <input
              className="hud-input"
              style={{ flex: 1, fontSize: 11.5, padding: '6px 9px' }}
              placeholder="Add another task (e.g. 'open my calendar')..."
              value={addInput}
              onChange={(e) => setAddInput(e.target.value)}
            />
            <button className="hud-btn" type="submit" disabled={busy || !addInput.trim()} style={{ fontSize: 11, padding: '5px 10px' }}>
              <Plus size={12} /> Add
            </button>
          </form>
        </div>
      )}

      {/* Workflow History */}
      {workflows.length > 1 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
          <div className="mono" style={{ fontSize: 10, color: '#64748b' }}>
            WORKFLOW HISTORY ({workflows.length})
          </div>
          {workflows.slice(0, 8).map((wf) => (
            <button
              key={wf.id}
              onClick={() => setSelectedId(wf.id)}
              style={{
                textAlign: 'left',
                background: current?.id === wf.id ? 'rgba(0,229,255,0.12)' : 'rgba(15,23,42,0.55)',
                border: current?.id === wf.id ? '1px solid rgba(0,229,255,0.4)' : '1px solid rgba(148,163,184,0.16)',
                borderRadius: 7,
                padding: '6px 9px',
                color: '#e2e8f0',
                cursor: 'pointer',
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, color: '#94a3b8' }} className="mono">
                <span>{wf.id} · {wf.tasks.length} tasks</span>
                <span>{wf.status}</span>
              </div>
              <div style={{ fontSize: 11.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', marginTop: 2 }}>
                {wf.goal}
              </div>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

import React, { useEffect, useState } from 'react'
import { Brain, Shield, KeyRound, Trash2, Plus, StopCircle, Terminal } from 'lucide-react'
import { apiDelete, apiGet, apiPost } from '../api'
import { AuditEntry, MemoryItem, TaskItem } from '../types'

interface Props {
  auditLogs: AuditEntry[]
  tasks: TaskItem[]
  onModelConfigChanged: () => void
}

export const MemorySecurityPanel: React.FC<Props> = ({ auditLogs, tasks, onModelConfigChanged }) => {
  const [memories, setMemories] = useState<MemoryItem[]>([])
  const [memTitle, setMemTitle] = useState('')
  const [memContent, setMemContent] = useState('')
  const [permissions, setPermissions] = useState<Record<string, boolean>>({})
  const [modelsInfo, setModelsInfo] = useState<any>(null)
  const [geminiKey, setGeminiKey] = useState('')
  const [msg, setMsg] = useState('')

  const loadAll = async () => {
    try {
      const [m, p, mod] = await Promise.all([
        apiGet('/api/memories'),
        apiGet('/api/security/permissions'),
        apiGet('/api/models'),
      ])
      setMemories(m.memories || [])
      setPermissions(p.permissions || {})
      setModelsInfo(mod)
    } catch {}
  }

  useEffect(() => {
    loadAll()
  }, [])

  const addMemory = async () => {
    if (!memTitle.trim() || !memContent.trim()) return
    try {
      await apiPost('/api/memories', {
        category: 'user_preference',
        title: memTitle.trim(),
        content: memContent.trim(),
      })
      setMemTitle('')
      setMemContent('')
      loadAll()
    } catch (e: any) {
      setMsg(e.message)
    }
  }

  const removeMemory = async (id: string) => {
    await apiDelete(`/api/memories/${id}`)
    loadAll()
  }

  const togglePermission = async (cat: string) => {
    const next = !permissions[cat]
    await apiPost('/api/security/permissions', { category: cat, enabled: next })
    setPermissions((prev) => ({ ...prev, [cat]: next }))
  }

  const saveGeminiKey = async () => {
    if (!geminiKey.trim()) return
    await apiPost('/api/vault/gemini-key', { api_key: geminiKey.trim() })
    setGeminiKey('')
    setMsg('Independent Gemini API key encrypted and stored in local vault.')
    loadAll()
    onModelConfigChanged()
  }

  const toggleCloudAI = async () => {
    const next = !modelsInfo?.config?.cloud_ai_enabled
    await apiPost('/api/models/config', { cloud_ai_enabled: next })
    setMsg(`Cloud Gemini AI ${next ? 'ENABLED' : 'DISABLED (Local-Only Mode)'}`)
    loadAll()
    onModelConfigChanged()
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {msg && (
        <div className="mono" style={{ fontSize: 11, color: '#00ffa3' }}>
          {msg}
        </div>
      )}

      {/* AI Brain & Independent Gemini Vault */}
      <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
        <div className="hud-title" style={{ marginBottom: 8 }}>
          <KeyRound size={12} style={{ marginRight: 6, verticalAlign: 'middle' }} />
          AI Routing & Independent Gemini Vault (Never Uses Antigravity)
        </div>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8, fontSize: 12 }}>
          <span>
            Cloud Inference (Independent Gemini API):{' '}
            <strong style={{ color: modelsInfo?.config?.cloud_ai_enabled ? '#00ffa3' : '#ffb703' }}>
              {modelsInfo?.config?.cloud_ai_enabled ? 'ENABLED' : 'DISABLED (LOCAL-ONLY)'}
            </strong>
          </span>
          <button className="hud-btn" onClick={toggleCloudAI}>
            {modelsInfo?.config?.cloud_ai_enabled ? 'Disable Cloud AI' : 'Enable Cloud AI'}
          </button>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <input
            type="password"
            className="hud-input"
            placeholder={
              modelsInfo?.providers?.gemini?.independent_key_configured
                ? 'Gemini API key stored in vault (enter new key to replace)'
                : 'Enter your own Gemini API key (stored encrypted locally)'
            }
            value={geminiKey}
            onChange={(e) => setGeminiKey(e.target.value)}
          />
          <button className="hud-btn" onClick={saveGeminiKey}>
            Encrypt & Save
          </button>
        </div>
      </div>

      {/* Security Permissions */}
      <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
        <div className="hud-title" style={{ marginBottom: 8 }}>
          <Shield size={12} style={{ marginRight: 6, verticalAlign: 'middle' }} />
          Tool Execution Permissions
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {Object.entries(permissions).map(([cat, enabled]) => (
            <button
              key={cat}
              className="hud-btn"
              style={{
                borderColor: enabled ? '#10b981' : 'rgba(255,77,79,0.5)',
                background: enabled ? 'rgba(16,185,129,0.14)' : 'rgba(255,77,79,0.1)',
              }}
              onClick={() => togglePermission(cat)}
            >
              {cat}: {enabled ? 'ALLOW' : 'BLOCK'}
            </button>
          ))}
        </div>
      </div>

      {/* Persistent SQLite Memory */}
      <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
        <div className="hud-title" style={{ marginBottom: 8 }}>
          <Brain size={12} style={{ marginRight: 6, verticalAlign: 'middle' }} />
          Persistent SQLite Memory ({memories.length})
        </div>
        <div style={{ display: 'flex', gap: 6, marginBottom: 8 }}>
          <input
            className="hud-input"
            style={{ width: '38%' }}
            placeholder="Title (e.g. Manta Vision)"
            value={memTitle}
            onChange={(e) => setMemTitle(e.target.value)}
          />
          <input
            className="hud-input"
            placeholder="Details, project path, preference..."
            value={memContent}
            onChange={(e) => setMemContent(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && addMemory()}
          />
          <button className="hud-btn" onClick={addMemory}>
            <Plus size={13} />
          </button>
        </div>
        <div style={{ maxHeight: 140, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 5 }}>
          {memories.map((m) => (
            <div
              key={m.id}
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                padding: '6px 8px',
                background: 'rgba(255,255,255,0.03)',
                borderRadius: 6,
                fontSize: 12,
              }}
            >
              <div>
                <strong>{m.title}</strong>{' '}
                <span style={{ color: '#7aa2bd', fontSize: 11 }}>— {m.content}</span>
              </div>
              <button
                className="hud-btn hud-btn-danger"
                style={{ padding: '3px 6px' }}
                onClick={() => removeMemory(m.id)}
              >
                <Trash2 size={12} />
              </button>
            </div>
          ))}
        </div>
      </div>

      {/* Active & Recent Autonomous Tasks */}
      {tasks.length > 0 && (
        <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
          <div className="hud-title" style={{ marginBottom: 8 }}>
            Autonomous Task Execution ({tasks.length})
          </div>
          {tasks.slice(0, 5).map((t) => (
            <div
              key={t.id}
              style={{
                padding: 8,
                background: 'rgba(0,0,0,0.3)',
                borderRadius: 6,
                marginBottom: 6,
                fontSize: 12,
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                <strong>{t.goal}</strong>
                <span className="mono" style={{ color: '#00e5ff' }}>
                  {t.status.toUpperCase()}
                </span>
              </div>
              {t.status === 'running' && (
                <button
                  className="hud-btn hud-btn-danger"
                  style={{ marginTop: 6, fontSize: 11 }}
                  onClick={() => apiPost(`/api/tasks/${t.id}/cancel`)}
                >
                  <StopCircle size={12} /> Cancel Task
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Tool Audit Log */}
      <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
        <div className="hud-title" style={{ marginBottom: 8 }}>
          <Terminal size={12} style={{ marginRight: 6, verticalAlign: 'middle' }} />
          Tool Execution Audit Log
        </div>
        <div style={{ maxHeight: 150, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 4 }}>
          {auditLogs.slice(0, 20).map((a) => (
            <div
              key={a.id}
              className="mono"
              style={{
                fontSize: 11,
                display: 'flex',
                justifyContent: 'space-between',
                padding: '4px 6px',
                background: 'rgba(255,255,255,0.025)',
                borderRadius: 4,
              }}
            >
              <span>
                <strong style={{ color: a.status === 'success' ? '#10b981' : '#ff4d4f' }}>
                  [{a.status.toUpperCase()}]
                </strong>{' '}
                {a.tool_name} — {a.summary}
              </span>
              <span style={{ color: '#7aa2bd' }}>{Math.round(a.duration_ms)}ms</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

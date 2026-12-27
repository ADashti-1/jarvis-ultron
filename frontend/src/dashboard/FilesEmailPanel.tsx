import React, { useEffect, useState } from 'react'
import { FolderSearch, Mail, Send, Trash2, Link2, BellRing, RefreshCw, Unlink } from 'lucide-react'
import { apiDelete, apiGet, apiPost, apiPut } from '../api'
import { EmailMonitorSettings } from '../types'

export const FilesEmailPanel: React.FC = () => {
  const [fileQuery, setFileQuery] = useState('')
  const [fileExt, setFileExt] = useState('')
  const [files, setFiles] = useState<any[]>([])
  const [emailStatus, setEmailStatus] = useState<any>(null)
  const [emailQuery, setEmailQuery] = useState('')
  const [emails, setEmails] = useState<any[]>([])
  const [outlookClientId, setOutlookClientId] = useState('')
  const [monitorSettings, setMonitorSettings] = useState<EmailMonitorSettings | null>(null)
  const [briefing, setBriefing] = useState<any>(null)
  const [msg, setMsg] = useState('')

  const loadEmailStatus = async () => {
    try {
      const [st, mon] = await Promise.all([
        apiGet('/api/email/status'),
        apiGet('/api/email/monitor/status').catch(() => null),
      ])
      setEmailStatus(st)
      if (mon?.settings) setMonitorSettings(mon.settings)
    } catch {}
  }

  const updateMonitor = async (patch: Record<string, unknown>) => {
    const res = await apiPut('/api/email/monitor/settings', patch)
    if (res?.settings) setMonitorSettings(res.settings)
  }

  const disconnectAccount = async (provider: string, account: string) => {
    const res = await apiPost('/api/email/accounts/disconnect', { provider, account })
    setMsg(res?.ok ? `Disconnected ${provider}: ${account}` : res?.error || 'Disconnect failed')
    loadEmailStatus()
  }

  const loadBriefing = async () => {
    const res = await apiGet('/api/email/monitor/briefing?hours=24')
    setBriefing(res)
  }

  useEffect(() => {
    loadEmailStatus()
  }, [])

  const searchFiles = async () => {
    setMsg('Searching local files...')
    const res = await apiGet(
      `/api/files/search?q=${encodeURIComponent(fileQuery)}&ext=${encodeURIComponent(fileExt)}`
    )
    setFiles(res.results || [])
    setMsg(`Found ${res.count || 0} matching item(s).`)
  }

  const searchEmails = async () => {
    setMsg('Searching connected email accounts...')
    const res = await apiGet(`/api/email/search?q=${encodeURIComponent(emailQuery)}`)
    if (!res.ok) {
      setMsg(res.error)
      setEmails([])
    } else {
      setEmails(res.messages || [])
      setMsg(`Retrieved ${res.count} email(s).`)
    }
  }

  const approveDraft = async (draftId: string) => {
    const res = await apiPost(`/api/email/drafts/${draftId}/send`)
    setMsg(res.ok ? `Draft ${draftId} sent.` : res.error)
    loadEmailStatus()
  }

  const discardDraft = async (draftId: string) => {
    await apiDelete(`/api/email/drafts/${draftId}`)
    loadEmailStatus()
  }

  const saveOutlookId = async () => {
    if (!outlookClientId.trim()) return
    await apiPost('/api/email/outlook/config', { client_id: outlookClientId.trim() })
    setOutlookClientId('')
    setMsg('Outlook Azure Client ID saved to encrypted vault.')
    loadEmailStatus()
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {msg && (
        <div className="mono" style={{ fontSize: 11, color: '#00e5ff' }}>
          {msg}
        </div>
      )}

      {/* Local File Search */}
      <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
        <div className="hud-title" style={{ marginBottom: 8 }}>
          <FolderSearch size={12} style={{ marginRight: 6, verticalAlign: 'middle' }} />
          Local Filesystem Search
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <input
            className="hud-input"
            placeholder="Search filename (e.g. tentacle, drone, UCL)..."
            value={fileQuery}
            onChange={(e) => setFileQuery(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && searchFiles()}
          />
          <input
            className="hud-input"
            style={{ width: 95 }}
            placeholder="ext (pdf)"
            value={fileExt}
            onChange={(e) => setFileExt(e.target.value)}
          />
          <button className="hud-btn" onClick={searchFiles}>
            Search
          </button>
        </div>
        {files.length > 0 && (
          <div style={{ marginTop: 10, maxHeight: 160, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 4 }}>
            {files.map((f, i) => (
              <div
                key={i}
                style={{
                  fontSize: 11,
                  padding: '5px 8px',
                  background: 'rgba(255,255,255,0.03)',
                  borderRadius: 4,
                  display: 'flex',
                  justifyContent: 'space-between',
                }}
              >
                <span className="mono" style={{ color: '#e0f7ff' }}>
                  {f.name}
                </span>
                <span style={{ color: '#7aa2bd', maxWidth: '55%', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {f.path}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Gmail & Outlook OAuth 2.0 Integration */}
      <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
        <div className="hud-title" style={{ marginBottom: 8 }}>
          <Mail size={12} style={{ marginRight: 6, verticalAlign: 'middle' }} />
          Gmail & Outlook OAuth 2.0 (Draft-First Safety Mode)
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, marginBottom: 10, fontSize: 12 }}>
          <div style={{ background: 'rgba(0,0,0,0.28)', padding: 8, borderRadius: 6 }}>
            <strong>Gmail API</strong>
            <div style={{ color: '#7aa2bd', fontSize: 11, marginTop: 4 }}>
              Accounts: {emailStatus?.gmail?.accounts?.join(', ') || 'None connected'}
            </div>
            <button
              className="hud-btn"
              style={{ marginTop: 6, fontSize: 11 }}
              onClick={async () => {
                const res = await apiPost('/api/email/gmail/connect')
                setMsg(res.ok ? `Connected Gmail: ${res.account}` : res.error)
                loadEmailStatus()
              }}
            >
              <Link2 size={12} /> Connect Gmail OAuth
            </button>
          </div>

          <div style={{ background: 'rgba(0,0,0,0.28)', padding: 8, borderRadius: 6 }}>
            <strong>Outlook (Microsoft Graph)</strong>
            <div style={{ color: '#7aa2bd', fontSize: 11, marginTop: 4 }}>
              Accounts: {emailStatus?.outlook?.accounts?.join(', ') || 'None connected'}
            </div>
            <div style={{ display: 'flex', gap: 4, marginTop: 6 }}>
              <input
                className="hud-input"
                style={{ fontSize: 11, padding: '4px 6px' }}
                placeholder="Azure Client ID"
                value={outlookClientId}
                onChange={(e) => setOutlookClientId(e.target.value)}
              />
              <button className="hud-btn" style={{ fontSize: 11 }} onClick={saveOutlookId}>
                Save
              </button>
            </div>
            <button
              className="hud-btn"
              style={{ marginTop: 6, fontSize: 11 }}
              onClick={async () => {
                const res = await apiPost('/api/email/outlook/connect')
                setMsg(res.ok ? `Connected Outlook: ${res.account}` : res.error)
                loadEmailStatus()
              }}
            >
              <Link2 size={12} /> Connect Outlook OAuth
            </button>
          </div>
        </div>

        {/* Inbox Search */}
        <div style={{ display: 'flex', gap: 8 }}>
          <input
            className="hud-input"
            placeholder="Search emails (e.g. UCL, Manta Vision)..."
            value={emailQuery}
            onChange={(e) => setEmailQuery(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && searchEmails()}
          />
          <button className="hud-btn" onClick={searchEmails}>
            Search Mail
          </button>
        </div>

        {emails.length > 0 && (
          <div style={{ marginTop: 10, maxHeight: 150, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 6 }}>
            {emails.map((em) => (
              <div key={em.id} style={{ padding: 8, background: 'rgba(255,255,255,0.03)', borderRadius: 6, fontSize: 12 }}>
                <div style={{ fontWeight: 700 }}>{em.subject}</div>
                <div style={{ fontSize: 11, color: '#7aa2bd' }}>
                  {em.sender} · {em.provider.toUpperCase()}
                </div>
                <div style={{ fontSize: 11, marginTop: 4 }}>{em.snippet}</div>
              </div>
            ))}
          </div>
        )}

        {/* Pending Email Drafts Awaiting Approval */}
        {emailStatus?.pending_drafts?.length > 0 && (
          <div style={{ marginTop: 12 }}>
            <div className="hud-title" style={{ marginBottom: 6, color: '#ffb703' }}>
              Drafts Awaiting Approval ({emailStatus.pending_drafts.length})
            </div>
            {emailStatus.pending_drafts.map((d: any) => (
              <div
                key={d.draft_id}
                style={{
                  padding: 10,
                  border: '1px solid rgba(255,183,3,0.4)',
                  borderRadius: 6,
                  marginBottom: 8,
                  fontSize: 12,
                }}
              >
                <div>
                  <strong>To:</strong> {d.to.join(', ')} · <strong>Subject:</strong> {d.subject}
                </div>
                <div style={{ margin: '6px 0', whiteSpace: 'pre-wrap', color: '#cbd5e1' }}>{d.body}</div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button className="hud-btn" onClick={() => approveDraft(d.draft_id)}>
                    <Send size={12} /> Approve & Send
                  </button>
                  <button className="hud-btn hud-btn-danger" onClick={() => discardDraft(d.draft_id)}>
                    <Trash2 size={12} /> Discard
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Intelligent Email Monitoring & Priority Notifications (Read-Only) */}
      {monitorSettings && (
        <div className="hud-panel" style={{ padding: 14 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <BellRing size={16} color="#00e5ff" />
              <span className="hud-title">Intelligent Email Monitoring (Read-Only)</span>
            </div>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={monitorSettings.enabled}
                onChange={(e) => updateMonitor({ enabled: e.target.checked })}
              />
              <span>{monitorSettings.enabled ? 'Enabled' : 'Disabled'}</span>
            </label>
          </div>

          <div style={{ fontSize: 11, color: '#7aa2bd', marginBottom: 10 }}>
            Monitors incoming emails read-only to surface urgent messages on the Dynamic Island. Never sends, replies, deletes, or modifies emails.
          </div>

          {/* Provider & Sensitivity Controls */}
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8, marginBottom: 10, fontSize: 12 }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <input
                type="checkbox"
                checked={monitorSettings.gmail_enabled}
                onChange={(e) => updateMonitor({ gmail_enabled: e.target.checked })}
              />
              Gmail Monitoring
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <input
                type="checkbox"
                checked={monitorSettings.outlook_enabled}
                onChange={(e) => updateMonitor({ outlook_enabled: e.target.checked })}
              />
              Outlook Monitoring
            </label>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <span style={{ color: '#7aa2bd' }}>Sensitivity:</span>
              <select
                className="hud-input"
                style={{ padding: '2px 6px', fontSize: 11 }}
                value={monitorSettings.sensitivity}
                onChange={(e) => updateMonitor({ sensitivity: e.target.value })}
              >
                <option value="low">Low (Critical Only)</option>
                <option value="medium">Medium (Balanced)</option>
                <option value="high">High (Broader)</option>
              </select>
            </div>
          </div>

          {/* Connected Accounts Per-Account Toggles & Revoke */}
          {((emailStatus?.gmail?.accounts?.length || 0) > 0 || (emailStatus?.outlook?.accounts?.length || 0) > 0) && (
            <div style={{ marginBottom: 10, display: 'flex', flexDirection: 'column', gap: 5 }}>
              <div style={{ fontSize: 11, color: '#7aa2bd', fontWeight: 600 }}>Per-Account Monitoring & Access</div>
              {[
                ...(emailStatus?.gmail?.accounts || []).map((a: string) => ({ provider: 'gmail', account: a })),
                ...(emailStatus?.outlook?.accounts || []).map((a: string) => ({ provider: 'outlook', account: a })),
              ].map(({ provider, account }) => {
                const key = `${provider}:${account}`
                const on = monitorSettings.account_toggles?.[key] ?? true
                return (
                  <div
                    key={key}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '5px 8px',
                      background: 'rgba(255,255,255,0.03)',
                      borderRadius: 6,
                      fontSize: 11.5,
                    }}
                  >
                    <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                      <input
                        type="checkbox"
                        checked={on}
                        onChange={(e) =>
                          updateMonitor({ account_toggles: { ...monitorSettings.account_toggles, [key]: e.target.checked } })
                        }
                      />
                      <span>[{provider.toUpperCase()}] {account}</span>
                    </label>
                    <button
                      className="hud-btn hud-btn-danger"
                      style={{ padding: '2px 7px', fontSize: 10 }}
                      onClick={() => disconnectAccount(provider, account)}
                    >
                      <Unlink size={10} /> Disconnect
                    </button>
                  </div>
                )
              })}
            </div>
          )}

          {/* Priority Categories */}
          <div style={{ marginBottom: 10 }}>
            <div style={{ fontSize: 11, color: '#7aa2bd', fontWeight: 600, marginBottom: 5 }}>Important Categories</div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, fontSize: 11.5 }}>
              {(
                [
                  ['action_required', 'Action Required'],
                  ['university_ucl', 'UCL / Deadlines'],
                  ['jobs_internships', 'Jobs & Internships'],
                  ['meetings_schedule', 'Meetings'],
                  ['financial_security', 'Financial & Security'],
                  ['time_sensitive', 'Time-Sensitive'],
                ] as const
              ).map(([catKey, label]) => (
                <label key={catKey} style={{ display: 'flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
                  <input
                    type="checkbox"
                    checked={Boolean(monitorSettings.categories[catKey])}
                    onChange={(e) =>
                      updateMonitor({ categories: { ...monitorSettings.categories, [catKey]: e.target.checked } })
                    }
                  />
                  {label}
                </label>
              ))}
            </div>
          </div>

          {/* Quiet Hours & Actions */}
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 10, fontSize: 11.5 }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={monitorSettings.quiet_hours_enabled}
                onChange={(e) => updateMonitor({ quiet_hours_enabled: e.target.checked })}
              />
              Quiet Hours
            </label>
            <input
              type="time"
              className="hud-input"
              style={{ width: 92, padding: '2px 5px', fontSize: 11 }}
              value={monitorSettings.quiet_hours_start}
              onChange={(e) => updateMonitor({ quiet_hours_start: e.target.value })}
            />
            <span>to</span>
            <input
              type="time"
              className="hud-input"
              style={{ width: 92, padding: '2px 5px', fontSize: 11 }}
              value={monitorSettings.quiet_hours_end}
              onChange={(e) => updateMonitor({ quiet_hours_end: e.target.value })}
            />
            <button
              className="hud-btn"
              style={{ marginLeft: 'auto', fontSize: 11 }}
              onClick={async () => {
                const res = await apiPost('/api/email/monitor/poll')
                setMsg(res.skipped ? res.reason : `Checked ${res.checked_accounts?.length || 0} account(s); ${res.new_important_count || 0} new important email(s).`)
              }}
            >
              <RefreshCw size={11} /> Check Now
            </button>
            <button className="hud-btn" style={{ fontSize: 11 }} onClick={loadBriefing}>
              Morning Briefing
            </button>
          </div>

          {briefing && (
            <div style={{ marginTop: 10, padding: 10, background: 'rgba(0,229,255,0.06)', border: '1px solid rgba(0,229,255,0.22)', borderRadius: 8, fontSize: 11.5 }}>
              <div style={{ fontWeight: 700, color: '#00e5ff', marginBottom: 4 }}>
                24h Email Briefing — {briefing.important_count} Important · {briefing.outstanding_replies?.length || 0} Replies Needed · {briefing.approaching_deadlines?.length || 0} Deadlines
              </div>
              <div style={{ color: '#94a3b8', fontSize: 11 }}>{briefing.low_priority_digest?.note}</div>
              {(briefing.important_emails || []).slice(0, 4).map((em: any) => (
                <div key={em.id} style={{ marginTop: 5, paddingTop: 5, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
                  <strong>{em.subject}</strong> — <span style={{ color: '#38bdf8' }}>{em.reason}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

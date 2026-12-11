import { useCallback, useEffect, useState } from 'react'
import {
  Check,
  ClipboardCopy,
  KeyRound,
  Link2,
  Plus,
  Shield,
  Trash2,
  UserPlus,
  Users,
} from 'lucide-react'
import type { ApiKeyRecord, ProjectSummary, ReviewSummary, ShareLinkRecord, UserRecord } from '../types'
import { api, formatRelativeTime } from '../api'

interface AdminViewProps {
  projects: ProjectSummary[]
  reviews: ReviewSummary[]
  onFlash: (msg: string) => void
}

export function AdminView({ projects, reviews, onFlash }: AdminViewProps) {
  const [tab, setTab] = useState<'users' | 'shares' | 'keys'>('users')
  const [users, setUsers] = useState<UserRecord[]>([])
  const [shares, setShares] = useState<ShareLinkRecord[]>([])
  const [keys, setKeys] = useState<ApiKeyRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')

  // Create Friend form
  const [newUser, setNewUser] = useState({ username: '', displayName: '', password: '' })
  // Add grant state per user
  const [grantTarget, setGrantTarget] = useState<{
    userId: number
    scopeType: 'project' | 'thread' | 'review'
    projectSlug: string
    scopeValue: string
    permission: 'viewer' | 'commenter'
  } | null>(null)

  // New API Key state
  const [newKeyName, setNewKeyName] = useState('')
  const [justCreatedKey, setJustCreatedKey] = useState('')
  const [copiedId, setCopiedId] = useState<string>('')

  const loadAll = useCallback(async () => {
    setLoading(true)
    setErr('')
    try {
      const [uRes, sRes, kRes] = await Promise.all([
        api.listUsers(),
        api.listShares(),
        api.listApiKeys(),
      ])
      setUsers(uRes.users)
      setShares(sRes.shares)
      setKeys(kRes.api_keys)
    } catch (ex) {
      setErr(String(ex))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    loadAll()
  }, [loadAll])

  const uniqueThreads = Array.from(
    new Map(
      reviews
        .filter((r) => r.thread_key)
        .map((r) => [`${r.project_slug}:${r.thread_key}`, { project: r.project_slug, thread: r.thread_key, title: r.title }]),
    ).values(),
  )

  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newUser.username.trim() || !newUser.password) return
    setErr('')
    try {
      await api.createUser({
        username: newUser.username.trim().toLowerCase(),
        display_name: newUser.displayName.trim() || newUser.username.trim(),
        password: newUser.password,
      })
      setNewUser({ username: '', displayName: '', password: '' })
      onFlash('Friend account created')
      loadAll()
    } catch (ex) {
      setErr(String(ex).replace(/^Error:\s*\d+:\s*/, ''))
    }
  }

  const handleAddGrant = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!grantTarget || !grantTarget.scopeValue) return
    setErr('')
    try {
      await api.addGrant(grantTarget.userId, {
        scope_type: grantTarget.scopeType,
        project_slug: grantTarget.projectSlug,
        scope_value: grantTarget.scopeValue,
        permission: grantTarget.permission,
      })
      setGrantTarget(null)
      onFlash('Permission grant added')
      loadAll()
    } catch (ex) {
      setErr(String(ex))
    }
  }

  const handleCreateKey = async (e: React.FormEvent) => {
    e.preventDefault()
    setErr('')
    try {
      const res = await api.createApiKey(newKeyName.trim() || 'Agent Key')
      setJustCreatedKey(res.key)
      setNewKeyName('')
      onFlash('Agent API key created')
      loadAll()
    } catch (ex) {
      setErr(String(ex))
    }
  }

  const copyText = async (key: string, text: string) => {
    await navigator.clipboard.writeText(text).catch(() => {})
    setCopiedId(key)
    window.setTimeout(() => setCopiedId((cur) => (cur === key ? '' : cur)), 2000)
  }

  return (
    <>
      <div className="page-title">
        <div>
          <div className="eyebrow">OWNER / SECURITY</div>
          <h1>Access &amp; Sharing</h1>
          <p className="subtitle">
            Manage Friend accounts, scoped project/thread/review permissions, secret Share Links, and Agent API keys.
          </p>
        </div>
      </div>

      <div className="filters" style={{ marginTop: 0 }}>
        <button className={`btn sm ${tab === 'users' ? 'selected' : ''}`} onClick={() => setTab('users')}>
          <Users size={13} /> Users &amp; Grants ({users.length})
        </button>
        <button className={`btn sm ${tab === 'shares' ? 'selected' : ''}`} onClick={() => setTab('shares')}>
          <Link2 size={13} /> Active Share Links ({shares.length})
        </button>
        <button className={`btn sm ${tab === 'keys' ? 'selected' : ''}`} onClick={() => setTab('keys')}>
          <KeyRound size={13} /> Agent API Keys ({keys.filter((k) => !k.revoked).length})
        </button>
      </div>

      {err && (
        <div style={{ marginBottom: 14, padding: '9px 12px', borderRadius: 6, background: '#4a2626', color: '#f6a09a', fontSize: 12 }}>
          {err}
        </div>
      )}

      {loading ? (
        <p className="muted">Loading security settings…</p>
      ) : tab === 'users' ? (
        <>
          <form className="panel" style={{ padding: 16, marginBottom: 18 }} onSubmit={handleCreateUser}>
            <div className="eyebrow" style={{ marginBottom: 10 }}>Create Friend Account</div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <input
                required
                placeholder="username (e.g. alex)"
                value={newUser.username}
                onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
                style={{ padding: '7px 9px', minWidth: 150 }}
              />
              <input
                placeholder="Display name (e.g. Alex)"
                value={newUser.displayName}
                onChange={(e) => setNewUser({ ...newUser, displayName: e.target.value })}
                style={{ padding: '7px 9px', minWidth: 160 }}
              />
              <input
                required
                type="password"
                placeholder="Temporary password (6+ chars)"
                value={newUser.password}
                onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
                style={{ padding: '7px 9px', minWidth: 190 }}
              />
              <button type="submit" className="btn primary sm">
                <UserPlus size={13} /> Add Friend
              </button>
            </div>
          </form>

          <div className="queue">
            {users.map((u) => (
              <div className="decision-card" key={u.id}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  {u.role === 'owner' ? <Shield size={15} color="var(--orange)" /> : <Users size={15} color="var(--blue)" />}
                  <strong>{u.display_name}</strong>
                  <span className="muted mono">@{u.username}</span>
                  <span className={`pill ${u.role === 'owner' ? 'green' : 'blue'}`}>{u.role}</span>
                  {!u.active && <span className="pill red">Disabled</span>}
                  <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
                    {u.role === 'friend' && (
                      <>
                        <button
                          className="btn sm"
                          onClick={() =>
                            setGrantTarget({
                              userId: u.id,
                              scopeType: 'project',
                              projectSlug: projects[0]?.slug || '',
                              scopeValue: projects[0]?.slug || '',
                              permission: 'commenter',
                            })
                          }
                        >
                          <Plus size={12} /> Grant Access
                        </button>
                        <button
                          className="btn ghost sm"
                          onClick={async () => {
                            const pw = window.prompt(`New password for @${u.username} (6+ chars):`)
                            if (!pw) return
                            await api.updateUser(u.id, { password: pw })
                            onFlash(`Password updated for @${u.username}`)
                          }}
                        >
                          Reset PW
                        </button>
                        <button
                          className="btn ghost sm"
                          onClick={async () => {
                            await api.updateUser(u.id, { active: !u.active })
                            onFlash(u.active ? `Disabled @${u.username}` : `Re-enabled @${u.username}`)
                            loadAll()
                          }}
                        >
                          {u.active ? 'Disable' : 'Enable'}
                        </button>
                        <button
                          className="btn ghost sm"
                          onClick={async () => {
                            if (!window.confirm(`Delete friend account @${u.username}?`)) return
                            await api.deleteUser(u.id)
                            onFlash(`Deleted @${u.username}`)
                            loadAll()
                          }}
                          title="Delete friend account"
                        >
                          <Trash2 size={12} />
                        </button>
                      </>
                    )}
                  </div>
                </div>

                {u.role === 'friend' && (
                  <div style={{ marginTop: 10 }}>
                    {u.grants.length === 0 ? (
                      <div className="muted" style={{ fontSize: 11.5 }}>
                        No grants yet — this user cannot see any projects or reviews until granted access.
                      </div>
                    ) : (
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        {u.grants.map((g) => (
                          <span className="pill" key={g.id} style={{ gap: 6 }}>
                            <strong>{g.scope_type}:</strong> {g.scope_value}
                            <span className={`pill ${g.permission === 'commenter' ? 'amber' : 'blue'}`} style={{ padding: '0 5px' }}>
                              {g.permission}
                            </span>
                            <button
                              type="button"
                              style={{ background: 'none', border: 0, color: 'var(--muted)', padding: 0, display: 'inline-flex' }}
                              onClick={async () => {
                                if (!g.id) return
                                await api.deleteGrant(g.id)
                                onFlash('Grant removed')
                                loadAll()
                              }}
                              title="Remove grant"
                            >
                              <Trash2 size={11} />
                            </button>
                          </span>
                        ))}
                      </div>
                    )}

                    {grantTarget && grantTarget.userId === u.id && (
                      <form onSubmit={handleAddGrant} className="share-box" style={{ marginTop: 10 }}>
                        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                          <select
                            value={grantTarget.scopeType}
                            onChange={(e) => {
                              const st = e.target.value as 'project' | 'thread' | 'review'
                              const defaultVal =
                                st === 'project'
                                  ? projects[0]?.slug || ''
                                  : st === 'thread'
                                    ? uniqueThreads[0]?.thread || ''
                                    : reviews[0]?.id || ''
                              const defaultProj =
                                st === 'project'
                                  ? defaultVal
                                  : st === 'thread'
                                    ? uniqueThreads[0]?.project || ''
                                    : reviews[0]?.project_slug || ''
                              setGrantTarget({ ...grantTarget, scopeType: st, projectSlug: defaultProj, scopeValue: defaultVal })
                            }}
                          >
                            <option value="project">Project</option>
                            <option value="thread">Thread / Work Order</option>
                            <option value="review">Single Review</option>
                          </select>

                          {grantTarget.scopeType === 'project' ? (
                            <select
                              value={grantTarget.scopeValue}
                              onChange={(e) => setGrantTarget({ ...grantTarget, projectSlug: e.target.value, scopeValue: e.target.value })}
                            >
                              {projects.map((p) => (
                                <option key={p.slug} value={p.slug}>{p.name}</option>
                              ))}
                            </select>
                          ) : grantTarget.scopeType === 'thread' ? (
                            <select
                              value={`${grantTarget.projectSlug}:::${grantTarget.scopeValue}`}
                              onChange={(e) => {
                                const [ps, tk] = e.target.value.split(':::')
                                setGrantTarget({ ...grantTarget, projectSlug: ps, scopeValue: tk })
                              }}
                              style={{ maxWidth: 280 }}
                            >
                              {uniqueThreads.map((t) => (
                                <option key={`${t.project}:${t.thread}`} value={`${t.project}:::${t.thread}`}>
                                  {t.thread} — {t.title}
                                </option>
                              ))}
                            </select>
                          ) : (
                            <select
                              value={grantTarget.scopeValue}
                              onChange={(e) => {
                                const rv = reviews.find((r) => r.id === e.target.value)
                                setGrantTarget({ ...grantTarget, projectSlug: rv?.project_slug || '', scopeValue: e.target.value })
                              }}
                              style={{ maxWidth: 280 }}
                            >
                              {reviews.map((r) => (
                                <option key={r.id} value={r.id}>
                                  {r.work_order ? `[${r.work_order}] ` : ''}{r.title}
                                </option>
                              ))}
                            </select>
                          )}

                          <select
                            value={grantTarget.permission}
                            onChange={(e) => setGrantTarget({ ...grantTarget, permission: e.target.value as 'viewer' | 'commenter' })}
                          >
                            <option value="commenter">Commenter (advisory)</option>
                            <option value="viewer">Viewer (read-only)</option>
                          </select>

                          <button type="submit" className="btn primary sm">Save Grant</button>
                          <button type="button" className="btn ghost sm" onClick={() => setGrantTarget(null)}>Cancel</button>
                        </div>
                      </form>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        </>
      ) : tab === 'shares' ? (
        <div className="panel" style={{ overflowX: 'auto' }}>
          {shares.length === 0 ? (
            <div style={{ padding: 28, textAlign: 'center' }} className="muted">
              No active share links. Open any review and click <strong>Share</strong> to create one.
            </div>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Label</th>
                  <th>Scope</th>
                  <th>Permission</th>
                  <th className="num">Visits</th>
                  <th>Expires</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {shares.map((s) => (
                  <tr key={s.id}>
                    <td><strong>{s.label || 'Untitled link'}</strong></td>
                    <td className="mono">{s.scope_type}: {s.scope_value}</td>
                    <td><span className={`pill ${s.permission === 'commenter' ? 'amber' : 'blue'}`}>{s.permission}</span></td>
                    <td className="num mono">{s.use_count}</td>
                    <td className="muted">{s.expires_at ? s.expires_at.slice(0, 10) : 'Never'}</td>
                    <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                      <button
                        className="btn sm"
                        style={{ marginRight: 6 }}
                        onClick={() => copyText(`share-${s.id}`, `${window.location.origin}${s.share_path}`)}
                      >
                        {copiedId === `share-${s.id}` ? <Check size={12} /> : <ClipboardCopy size={12} />}
                        {copiedId === `share-${s.id}` ? 'Copied' : 'Copy Link'}
                      </button>
                      <button
                        className="btn ghost sm"
                        onClick={async () => {
                          await api.revokeShare(s.id)
                          onFlash('Share link revoked')
                          loadAll()
                        }}
                      >
                        <Trash2 size={12} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      ) : (
        <>
          <form className="panel" style={{ padding: 16, marginBottom: 18 }} onSubmit={handleCreateKey}>
            <div className="eyebrow" style={{ marginBottom: 10 }}>Generate Agent API Key</div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <input
                placeholder="Key name (e.g. Workstation Claude Code)"
                value={newKeyName}
                onChange={(e) => setNewKeyName(e.target.value)}
                style={{ padding: '7px 9px', minWidth: 240 }}
              />
              <button type="submit" className="btn primary sm">
                <KeyRound size={13} /> Generate Key
              </button>
            </div>
            {justCreatedKey && (
              <div className="history-card" style={{ borderColor: '#2f5543', background: '#17231d', marginTop: 12 }}>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>New key created (copy now — shown once):</div>
                <div className="code-block" style={{ padding: 8, background: '#111315', borderRadius: 5, userSelect: 'all' }}>
                  REVIEW_HUB_API_KEY={justCreatedKey}
                </div>
                <button
                  type="button"
                  className="btn sm"
                  style={{ marginTop: 8 }}
                  onClick={() => copyText('new-key', `REVIEW_HUB_API_KEY=${justCreatedKey}`)}
                >
                  {copiedId === 'new-key' ? <Check size={12} /> : <ClipboardCopy size={12} />}
                  {copiedId === 'new-key' ? 'Copied' : 'Copy hosts.env line'}
                </button>
              </div>
            )}
          </form>

          <div className="panel" style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Prefix</th>
                  <th>Last Used</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {keys.map((k) => (
                  <tr key={k.id}>
                    <td><strong>{k.name}</strong></td>
                    <td className="mono">{k.key_prefix}…</td>
                    <td className="muted">{k.last_used_at ? formatRelativeTime(k.last_used_at) : 'Never'}</td>
                    <td>
                      <span className={`pill ${k.revoked ? 'red' : 'green'}`}>
                        {k.revoked ? 'Revoked' : 'Active'}
                      </span>
                    </td>
                    <td style={{ textAlign: 'right' }}>
                      {!k.revoked && (
                        <button
                          className="btn ghost sm"
                          onClick={async () => {
                            if (!window.confirm(`Revoke API key "${k.name}"? Agents using it will get 401.`)) return
                            await api.revokeApiKey(k.id)
                            onFlash('API key revoked')
                            loadAll()
                          }}
                        >
                          Revoke
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  )
}

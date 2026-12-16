import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Check,
  ClipboardCopy,
  FolderPlus,
  Gamepad2,
  HardDrive,
  KeyRound,
  Link2,
  Plus,
  Shield,
  Trash2,
  UserPlus,
  Users,
  X,
} from 'lucide-react'
import type {
  AdminProjectRecord,
  BackupOverview,
  ApiKeyRecord,
  AuthState,
  DirectoryUser,
  GrantPermission,
  GrantRecord,
  GrantScopeType,
  ProjectSummary,
  ReviewSummary,
  ShareLinkRecord,
  UserRecord,
} from '../types'
import {
  ROLE_DESCRIPTIONS,
  api,
  canContributePerm,
  canManageProjectPerm,
  formatBytes,
  formatRelativeTime,
  formatRoleLabel,
} from '../api'
import {
  DEFAULT_DEPARTMENTS,
  MAX_PASSWORD_LEN,
  MIN_PASSWORD_LEN,
  copyTextToClipboard,
  errorMessage,
} from '../utils'
import { Modal } from './Modal'

const GRANT_ROLE_ORDER: GrantPermission[] = ['co_owner', 'lead', 'contributor', 'trusted', 'commenter', 'viewer']

function rolePillColor(perm: string): string {
  if (perm === 'co_owner' || perm === 'owner') return 'green'
  if (perm === 'lead') return 'amber'
  if (perm === 'contributor') return 'blue'
  if (perm === 'trusted') return 'green'
  if (perm === 'commenter') return 'amber'
  return ''
}

function RoleDescriptionBox({ permission }: { permission: GrantPermission }) {
  const info = ROLE_DESCRIPTIONS[permission]
  if (!info) return null
  return (
    <div
      style={{
        marginTop: 8,
        padding: '8px 10px',
        borderRadius: 6,
        background: '#16181c',
        border: '1px solid var(--line)',
        fontSize: 11.5,
        lineHeight: 1.5,
      }}
    >
      <div>
        <strong>{info.label}</strong> — <span className="muted">{info.short}</span>
      </div>
      <div style={{ marginTop: 3 }}>
        <span className="muted">In browser:</span> {info.human}
      </div>
      <div>
        <span className="muted">Their agents:</span> {info.agent}
      </div>
    </div>
  )
}

function RoleGuidePanel() {
  return (
    <div className="panel" style={{ padding: 14, marginTop: 18 }}>
      <div className="eyebrow" style={{ marginBottom: 8 }}>Role Guide — Set Up Your Team Your Way</div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 10 }}>
        {GRANT_ROLE_ORDER.map((r) => {
          const info = ROLE_DESCRIPTIONS[r]
          return (
            <div
              key={r}
              style={{
                padding: '9px 11px',
                borderRadius: 6,
                background: '#17191c',
                border: '1px solid var(--line)',
                fontSize: 11.5,
                lineHeight: 1.45,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                <span className={`pill ${rolePillColor(r)}`}>{info.label}</span>
                <span className="muted">{info.short}</span>
              </div>
              <div>{info.human}</div>
              <div className="muted" style={{ marginTop: 3 }}>
                <strong>Agents:</strong> {info.agent}
              </div>
            </div>
          )
        })}
      </div>
      <div className="muted" style={{ fontSize: 11.5, marginTop: 10, lineHeight: 1.5 }}>
        <strong>Common setups:</strong>{' '}
        <em>Solo Director + Builders</em> → give teammates <strong>Contributor</strong> on the whole game.{' '}
        <em>Department Leads</em> → give a teammate <strong>Contributor</strong> on the game + <strong>Lead</strong> on their department (e.g. Art).{' '}
        <em>Equal Co-Founders</em> → give partners <strong>Co-owner</strong> on the whole game.
      </div>
    </div>
  )
}

interface AdminViewProps {
  auth: AuthState
  projects: ProjectSummary[]
  reviews: ReviewSummary[]
  onFlash: (msg: string) => void
  onProjectsChanged: (selectSlug?: string) => Promise<void> | void
}

function slugifyName(s: string): string {
  return s
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
}

export function AdminView({ auth, projects, reviews, onFlash, onProjectsChanged }: AdminViewProps) {
  const isSiteAdmin = Boolean(auth.is_site_admin || auth.is_owner)
  const canCreate = Boolean(auth.can_create_projects || isSiteAdmin)
  const manageableProjects = useMemo(
    () => projects.filter((p) => isSiteAdmin || canManageProjectPerm(p.my_permission)),
    [projects, isSiteAdmin],
  )
  const teamProjects = useMemo(
    () => projects.filter((p) => isSiteAdmin || canContributePerm(p.my_permission)),
    [projects, isSiteAdmin],
  )

  const [tab, setTab] = useState<'games' | 'keys' | 'shares' | 'users' | 'storage'>(
    isSiteAdmin ? 'users' : manageableProjects.length > 0 || canCreate ? 'games' : 'keys',
  )
  const [users, setUsers] = useState<UserRecord[]>([])
  const [directory, setDirectory] = useState<DirectoryUser[]>([])
  const [shares, setShares] = useState<ShareLinkRecord[]>([])
  const [keys, setKeys] = useState<ApiKeyRecord[]>([])
  const [showAllKeys, setShowAllKeys] = useState(false)
  const [adminProjects, setAdminProjects] = useState<AdminProjectRecord[]>([])
  const [allAdminReviews, setAllAdminReviews] = useState<ReviewSummary[] | null>(null)
  const [serverTotalBytes, setServerTotalBytes] = useState(0)
  const [grantsByProject, setGrantsByProject] = useState<Record<string, GrantRecord[]>>({})
  const [initialLoading, setInitialLoading] = useState(true)
  const [err, setErr] = useState('')
  const loadSeqRef = useRef(0)

  // Reset password modal (replaces window.prompt)
  const [resetPwUser, setResetPwUser] = useState<UserRecord | null>(null)
  const [resetPwValue, setResetPwValue] = useState('')
  const [resetPwBusy, setResetPwBusy] = useState(false)
  const [resetPwErr, setResetPwErr] = useState('')

  // Create Game form
  const [newGame, setNewGame] = useState({ name: '', slug: '', description: '' })
  // Per-game team/friend grant form
  const [gameShareTarget, setGameShareTarget] = useState<{
    slug: string
    userId: string
    scopeType: 'project' | 'dept'
    deptId: string
    permission: GrantPermission
  } | null>(null)

  // Site Admin: Create Friend form
  const [newUser, setNewUser] = useState({
    username: '',
    displayName: '',
    password: '',
    canCreateProjects: false,
  })
  // Site Admin: Add grant state per user
  const [grantTarget, setGrantTarget] = useState<{
    userId: number
    scopeType: GrantScopeType
    projectSlug: string
    scopeValue: string
    permission: GrantPermission
  } | null>(null)

  // New API Key state
  const [newKeyName, setNewKeyName] = useState('')
  const [newKeyProject, setNewKeyProject] = useState('')
  const [newKeyExpiry, setNewKeyExpiry] = useState('')
  const [justCreatedKey, setJustCreatedKey] = useState('')
  const [copiedId, setCopiedId] = useState<string>('')

  const loadAll = useCallback(async () => {
    const seq = ++loadSeqRef.current
    setErr('')
    try {
      const [dirRes, sRes, kRes] = await Promise.all([
        api.listDirectoryUsers().catch(() => ({ users: [] as DirectoryUser[] })),
        api.listShares().catch(() => ({ shares: [] as ShareLinkRecord[] })),
        api.listApiKeys(isSiteAdmin && showAllKeys).catch(() => ({ api_keys: [] as ApiKeyRecord[] })),
      ])
      if (seq !== loadSeqRef.current) return
      setDirectory(dirRes.users)
      setShares(sRes.shares)
      setKeys(kRes.api_keys)

      // Load grants for each owned or co-owned project
      const grantEntries = await Promise.all(
        manageableProjects.map(async (p) => {
          try {
            const gRes = await api.listProjectGrants(p.slug)
            return [p.slug, gRes.grants] as const
          } catch {
            return [p.slug, [] as GrantRecord[]] as const
          }
        }),
      )
      if (seq !== loadSeqRef.current) return
      setGrantsByProject(Object.fromEntries(grantEntries))

      if (isSiteAdmin) {
        const [uRes, pRes] = await Promise.all([api.listUsers(), api.listAdminProjects()])
        if (seq !== loadSeqRef.current) return
        setUsers(uRes.users)
        setAdminProjects(pRes.projects)
        setServerTotalBytes(pRes.total_storage_bytes)
      }
    } catch (ex) {
      if (seq !== loadSeqRef.current) return
      setErr(errorMessage(ex, 'Could not load settings.'))
    } finally {
      if (seq === loadSeqRef.current) setInitialLoading(false)
    }
  }, [isSiteAdmin, showAllKeys, manageableProjects])

  useEffect(() => {
    loadAll()
  }, [loadAll])

  // Fetch all reviews across games when site admin opens the Users & Grants tab
  useEffect(() => {
    if (!isSiteAdmin || tab !== 'users') return
    let active = true
    api
      .getReviews({ project: 'all' })
      .then((res) => {
        if (active) setAllAdminReviews(res.reviews)
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [isSiteAdmin, tab])

  // Fall back to Keys tab if current tab is no longer available
  useEffect(() => {
    if (tab === 'games' && manageableProjects.length === 0 && !canCreate) setTab('keys')
    else if (tab === 'shares' && manageableProjects.length === 0 && !isSiteAdmin) setTab('keys')
    else if ((tab === 'users' || tab === 'storage') && !isSiteAdmin) setTab('keys')
  }, [tab, manageableProjects.length, canCreate, isSiteAdmin])

  const switchTab = (next: 'games' | 'keys' | 'shares' | 'users' | 'storage') => {
    if (next !== tab) setJustCreatedKey('')
    setTab(next)
  }

  const ownedReviews = useMemo(() => {
    const ownedSet = new Set(manageableProjects.map((p) => p.slug))
    const pool = allAdminReviews ?? reviews
    return pool.filter((r) => ownedSet.has(r.project_slug))
  }, [allAdminReviews, reviews, manageableProjects])

  const uniqueThreads = Array.from(
    new Map(
      ownedReviews
        .filter((r) => r.thread_key)
        .map((r) => [`${r.project_slug}:${r.thread_key}`, { project: r.project_slug, thread: r.thread_key, title: r.title }]),
    ).values(),
  )

  const handleCreateGame = async (e: React.FormEvent) => {
    e.preventDefault()
    const name = newGame.name.trim()
    const slug = slugifyName(newGame.slug.trim() || name)
    if (!name || !slug) return
    setErr('')
    try {
      const res = await api.createProject({
        slug,
        name,
        description: newGame.description.trim(),
      })
      setNewGame({ name: '', slug: '', description: '' })
      onFlash(`Created private game "${res.name}" (${res.slug})`)
      await onProjectsChanged(res.slug)
    } catch (ex) {
      setErr(String(ex).replace(/^Error:\s*\d+:\s*/, ''))
    }
  }

  const handleGrantGameFriend = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!gameShareTarget || !gameShareTarget.userId) return
    const isDept = gameShareTarget.scopeType === 'dept'
    const scopeValue = isDept ? gameShareTarget.deptId : gameShareTarget.slug
    if (!scopeValue) return
    setErr('')
    try {
      await api.addGrant(Number(gameShareTarget.userId), {
        scope_type: gameShareTarget.scopeType,
        project_slug: gameShareTarget.slug,
        scope_value: scopeValue,
        permission: isDept && gameShareTarget.permission === 'co_owner' ? 'lead' : gameShareTarget.permission,
      })
      setGameShareTarget(null)
      onFlash('Team/friend role granted')
      loadAll()
    } catch (ex) {
      setErr(String(ex).replace(/^Error:\s*\d+:\s*/, ''))
    }
  }

  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newUser.username.trim() || !newUser.password) return
    setErr('')
    try {
      await api.createUser({
        username: newUser.username.trim().toLowerCase(),
        display_name: newUser.displayName.trim() || newUser.username.trim(),
        password: newUser.password,
        can_create_projects: newUser.canCreateProjects,
      })
      setNewUser({ username: '', displayName: '', password: '', canCreateProjects: false })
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
      setErr(String(ex).replace(/^Error:\s*\d+:\s*/, ''))
    }
  }

  const handleCreateKey = async (e: React.FormEvent) => {
    e.preventDefault()
    setErr('')
    try {
      const res = await api.createApiKey(
        newKeyName.trim() || 'Agent Key',
        newKeyProject,
        newKeyExpiry ? Number(newKeyExpiry) : null,
      )
      setJustCreatedKey(res.key)
      setNewKeyName('')
      setNewKeyProject('')
      setNewKeyExpiry('')
      onFlash('Agent API key created')
      loadAll()
    } catch (ex) {
      setErr(String(ex).replace(/^Error:\s*\d+:\s*/, ''))
    }
  }

  const copyText = async (key: string, text: string) => {
    const ok = await copyTextToClipboard(text)
    if (!ok) {
      setErr('Could not copy to clipboard.')
      return
    }
    setCopiedId(key)
    window.setTimeout(() => setCopiedId((cur) => (cur === key ? '' : cur)), 2000)
  }

  const runAction = async (fn: () => Promise<void>, fallbackErr: string) => {
    setErr('')
    try {
      await fn()
    } catch (ex) {
      setErr(errorMessage(ex, fallbackErr))
    }
  }

  const handleResetPassword = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!resetPwUser || resetPwBusy) return
    if (resetPwValue.length < MIN_PASSWORD_LEN) {
      setResetPwErr(`Temporary password must be at least ${MIN_PASSWORD_LEN} characters.`)
      return
    }
    setResetPwBusy(true)
    setResetPwErr('')
    try {
      await api.updateUser(resetPwUser.id, { password: resetPwValue })
      onFlash(`Password updated for @${resetPwUser.username}`)
      setResetPwUser(null)
      setResetPwValue('')
    } catch (ex) {
      setResetPwErr(errorMessage(ex, 'Could not set the password.'))
    } finally {
      setResetPwBusy(false)
    }
  }

  const defaultQuotaMb = auth.default_quota_mb ?? 500
  const maxFileMb = auth.max_file_mb ?? 100
  const hubOrigin = window.location.origin

  return (
    <>
      <div className="page-title">
        <div>
          <div className="eyebrow">{isSiteAdmin ? 'SITE ADMIN / STUDIO' : 'CREATOR / STUDIO'}</div>
          <h1>{isSiteAdmin ? 'Admin, Games & Sharing' : 'My Games, Sharing & Agent Keys'}</h1>
          <p className="subtitle">
            {isSiteAdmin
              ? 'Manage friend accounts, per-user game-creation toggles, per-game storage quotas, share links, and Agent API keys.'
              : 'Create your own private games, share them with friends for feedback & ideas, and generate Agent API keys scoped strictly to your games.'}
          </p>
        </div>
      </div>

      <div className="filters" style={{ marginTop: 0 }}>
        {(manageableProjects.length > 0 || canCreate) && (
          <button className={`btn sm ${tab === 'games' ? 'selected' : ''}`} onClick={() => switchTab('games')}>
            <Gamepad2 size={13} /> My Games ({manageableProjects.length})
          </button>
        )}
        <button className={`btn sm ${tab === 'keys' ? 'selected' : ''}`} onClick={() => switchTab('keys')}>
          <KeyRound size={13} /> Agent API Keys ({keys.filter((k) => !k.revoked && !k.expired).length})
        </button>
        {(manageableProjects.length > 0 || isSiteAdmin) && (
          <button className={`btn sm ${tab === 'shares' ? 'selected' : ''}`} onClick={() => switchTab('shares')}>
            <Link2 size={13} /> Share Links ({shares.length})
          </button>
        )}
        {isSiteAdmin && (
          <>
            <button className={`btn sm ${tab === 'users' ? 'selected' : ''}`} onClick={() => switchTab('users')}>
              <Users size={13} /> Users &amp; Grants ({users.length})
            </button>
            <button className={`btn sm ${tab === 'storage' ? 'selected' : ''}`} onClick={() => switchTab('storage')}>
              <HardDrive size={13} /> Server Storage ({adminProjects.length})
            </button>
          </>
        )}
      </div>

      {err && (
        <div role="alert" style={{ marginBottom: 14, padding: '9px 12px', borderRadius: 6, background: '#4a2626', color: '#f6a09a', fontSize: 12 }}>
          {err}
        </div>
      )}

      {initialLoading ? (
        <p className="muted">Loading settings…</p>
      ) : tab === 'games' ? (
        <>
          {canCreate && (
            <form className="panel" style={{ padding: 16, marginBottom: 18 }} onSubmit={handleCreateGame}>
              <div className="eyebrow" style={{ marginBottom: 8 }}>Create New Game (Private Until Shared)</div>
              <p className="muted" style={{ fontSize: 12, marginBottom: 10 }}>
                New games start private to you and your AI agents.{' '}
                {isSiteAdmin
                  ? `Your games have unlimited storage (max ${maxFileMb} MB/file).`
                  : `Storage limit: ${defaultQuotaMb} MB per game, max ${maxFileMb} MB per file.`}
              </p>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <input
                  required
                  placeholder="Game title (e.g. Starlight Drift)"
                  value={newGame.name}
                  onChange={(e) =>
                    setNewGame((cur) => ({
                      ...cur,
                      name: e.target.value,
                      slug: cur.slug === slugifyName(cur.name) ? slugifyName(e.target.value) : cur.slug,
                    }))
                  }
                  style={{ padding: '7px 9px', minWidth: 200 }}
                />
                <input
                  placeholder="slug (e.g. starlight-drift)"
                  value={newGame.slug}
                  onChange={(e) => setNewGame({ ...newGame, slug: e.target.value })}
                  style={{ padding: '7px 9px', minWidth: 160 }}
                />
                <input
                  placeholder="Short description (optional)"
                  value={newGame.description}
                  onChange={(e) => setNewGame({ ...newGame, description: e.target.value })}
                  style={{ padding: '7px 9px', flex: 1, minWidth: 200 }}
                />
                <button type="submit" className="btn primary sm">
                  <FolderPlus size={13} /> Create Game
                </button>
              </div>
            </form>
          )}

          {manageableProjects.length === 0 ? (
            <div className="panel" style={{ padding: 28, textAlign: 'center' }}>
              <Gamepad2 size={24} className="muted" style={{ marginBottom: 8 }} />
              <div style={{ fontWeight: 600 }}>You don&apos;t own or co-own any games yet</div>
              <p className="subtitle" style={{ marginTop: 4 }}>
                {canCreate
                  ? 'Create one above, or generate an Agent API key and let your AI agent upload its first review.'
                  : 'Ask a game owner to invite you as a Contributor, Lead, or Co-owner, or ask the server admin to enable game creation.'}
              </p>
            </div>
          ) : (
            <>
              <div className="queue">
                {manageableProjects.map((p) => {
                  const used = p.storage_used_bytes || 0
                  const quotaMb = p.storage_quota_mb || 0
                  const pct = quotaMb > 0 ? Math.min(100, Math.round((used / (quotaMb * 1024 * 1024)) * 100)) : 0
                  const pGrants = grantsByProject[p.slug] || []
                  const canDeleteThis = isSiteAdmin || p.my_permission === 'owner'
                  const deptList = p.departments?.length ? p.departments : DEFAULT_DEPARTMENTS
                  return (
                    <div className="decision-card" key={p.slug}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <Gamepad2 size={15} color="var(--orange)" />
                        <strong>{p.name}</strong>
                        <span className="pill mono">{p.slug}</span>
                        {p.my_permission === 'co_owner' && <span className="pill green">Co-owner</span>}
                        <span className="pill">{p.review_count} review{p.review_count === 1 ? '' : 's'}</span>
                        <span className="pill blue">
                          {formatBytes(used)}
                          {quotaMb > 0 ? ` / ${quotaMb} MB` : ' · unlimited'}
                        </span>
                        <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
                          <button
                            className="btn sm"
                            onClick={() => onProjectsChanged(p.slug)}
                          >
                            Open
                          </button>
                          {directory.length > 0 && (
                            <button
                              className="btn sm"
                              onClick={() =>
                                setGameShareTarget({
                                  slug: p.slug,
                                  userId: String(directory[0].id),
                                  scopeType: 'project',
                                  deptId: deptList[0]?.id || 'art',
                                  permission: 'contributor',
                                })
                              }
                            >
                              <UserPlus size={12} /> Assign Role
                            </button>
                          )}
                          {canDeleteThis && (
                            <button
                              className="btn ghost sm"
                              title="Delete game and all its media"
                              onClick={() => {
                                if (!window.confirm(`Permanently delete game "${p.name}" (${p.slug}) and all its reviews/media?`)) return
                                runAction(async () => {
                                  await api.deleteProject(p.slug)
                                  onFlash(`Deleted game "${p.name}"`)
                                  await onProjectsChanged()
                                  loadAll()
                                }, 'Could not delete game.')
                              }}
                            >
                              <Trash2 size={12} />
                            </button>
                          )}
                        </div>
                      </div>

                      {quotaMb > 0 && (
                        <div style={{ marginTop: 8, maxWidth: 340 }}>
                          <div className="progress-track" style={{ height: 5 }}>
                            <div
                              className="progress-fill"
                              style={{
                                width: `${pct}%`,
                                background: pct >= 90 ? 'var(--red)' : pct >= 75 ? 'var(--amber)' : undefined,
                              }}
                            />
                          </div>
                        </div>
                      )}

                      <div style={{ marginTop: 10 }}>
                        {pGrants.length === 0 ? (
                          <div className="muted" style={{ fontSize: 11.5 }}>
                            Private — only visible to you (and your agents). Assign team or friend roles above, or create a Share Link on any review.
                          </div>
                        ) : (
                          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                            {pGrants.map((g) => (
                              <span className="pill" key={g.id} style={{ gap: 6 }}>
                                <strong>{g.display_name || `@${g.username}`}</strong>
                                <span className="muted">
                                  ({g.scope_type === 'dept' ? `dept: ${g.scope_value}` : g.scope_type})
                                </span>
                                <span className={`pill ${rolePillColor(g.permission)}`} style={{ padding: '0 5px' }}>
                                  {formatRoleLabel(g.permission)}
                                </span>
                                <button
                                  type="button"
                                  style={{ background: 'none', border: 0, color: 'var(--muted)', padding: 0, display: 'inline-flex' }}
                                  onClick={() => {
                                    if (!g.id) return
                                    const gid = g.id
                                    runAction(async () => {
                                      await api.deleteGrant(gid)
                                      onFlash('Role removed')
                                      loadAll()
                                    }, 'Could not remove role.')
                                  }}
                                  title="Revoke access"
                                >
                                  <Trash2 size={11} />
                                </button>
                              </span>
                            ))}
                          </div>
                        )}

                        {gameShareTarget && gameShareTarget.slug === p.slug && (
                          <form onSubmit={handleGrantGameFriend} className="share-box" style={{ marginTop: 10 }}>
                            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                              <select
                                value={gameShareTarget.userId}
                                onChange={(e) => setGameShareTarget({ ...gameShareTarget, userId: e.target.value })}
                              >
                                {directory.map((d) => (
                                  <option key={d.id} value={d.id}>
                                    {d.display_name} (@{d.username})
                                  </option>
                                ))}
                              </select>
                              <select
                                value={gameShareTarget.scopeType}
                                onChange={(e) => {
                                  const st = e.target.value as 'project' | 'dept'
                                  setGameShareTarget({
                                    ...gameShareTarget,
                                    scopeType: st,
                                    permission: st === 'dept' && gameShareTarget.permission === 'co_owner' ? 'lead' : gameShareTarget.permission,
                                  })
                                }}
                              >
                                <option value="project">Whole game</option>
                                <option value="dept">Single department</option>
                              </select>
                              {gameShareTarget.scopeType === 'dept' && (
                                <select
                                  value={gameShareTarget.deptId}
                                  onChange={(e) => setGameShareTarget({ ...gameShareTarget, deptId: e.target.value })}
                                >
                                  {deptList.map((d) => (
                                    <option key={d.id} value={d.id}>
                                      {d.name} ({d.id})
                                    </option>
                                  ))}
                                </select>
                              )}
                              <select
                                value={gameShareTarget.permission}
                                onChange={(e) =>
                                  setGameShareTarget({
                                    ...gameShareTarget,
                                    permission: e.target.value as GrantPermission,
                                  })
                                }
                              >
                                {GRANT_ROLE_ORDER.filter((r) => !(gameShareTarget.scopeType === 'dept' && r === 'co_owner')).map((r) => (
                                  <option key={r} value={r}>
                                    {ROLE_DESCRIPTIONS[r].label} — {ROLE_DESCRIPTIONS[r].short}
                                  </option>
                                ))}
                              </select>
                              <button type="submit" className="btn primary sm">Save Role</button>
                              <button type="button" className="btn ghost sm" onClick={() => setGameShareTarget(null)}>Cancel</button>
                            </div>
                            <RoleDescriptionBox permission={gameShareTarget.permission} />
                          </form>
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>
              <RoleGuidePanel />
            </>
          )}
        </>
      ) : tab === 'keys' ? (
        <>
          <form className="panel" style={{ padding: 16, marginBottom: 18 }} onSubmit={handleCreateKey}>
            <div className="eyebrow" style={{ marginBottom: 6 }}>Generate Agent API Key</div>
            <p className="muted" style={{ fontSize: 12, marginBottom: 10 }}>
              Give this key to Claude Code, Antigravity, OpenCode, or scripts. Keys inherit access only to{' '}
              <strong>games you own or hold Contributor / Lead / Co-owner roles on</strong>. Agents can read{' '}
              <code>{hubOrigin}/api/agent-guide</code> or connect directly via MCP at <code>{hubOrigin}/mcp</code>.
            </p>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <input
                placeholder="Key name (e.g. My Laptop Claude Code)"
                value={newKeyName}
                onChange={(e) => setNewKeyName(e.target.value)}
                style={{ padding: '7px 9px', minWidth: 230 }}
              />
              {teamProjects.length > 0 && (
                <select
                  value={newKeyProject}
                  onChange={(e) => setNewKeyProject(e.target.value)}
                  style={{ height: 34, fontSize: 12 }}
                >
                  <option value="">All games I own or contribute to</option>
                  {teamProjects.map((p) => (
                    <option key={p.slug} value={p.slug}>
                      Lock to: {p.name} ({p.slug})
                    </option>
                  ))}
                </select>
              )}
              <select
                value={newKeyExpiry}
                onChange={(e) => setNewKeyExpiry(e.target.value)}
                style={{ height: 34, fontSize: 12 }}
                aria-label="Key expiry"
              >
                <option value="">Never expires</option>
                <option value="30">Expires in 30 days</option>
                <option value="90">Expires in 90 days</option>
                <option value="365">Expires in 1 year</option>
              </select>
              <button type="submit" className="btn primary sm">
                <KeyRound size={13} /> Generate Key
              </button>
            </div>
            {justCreatedKey && (
              <div className="history-card" style={{ borderColor: '#2f5543', background: '#17231d', marginTop: 12 }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
                  <strong>New key created (copy now — shown once):</strong>
                  <button
                    type="button"
                    className="btn ghost sm"
                    onClick={() => setJustCreatedKey('')}
                    aria-label="Dismiss key"
                    title="Dismiss key"
                  >
                    <X size={13} />
                  </button>
                </div>
                <div className="code-block" style={{ padding: 8, background: '#111315', borderRadius: 5, userSelect: 'all', whiteSpace: 'pre-wrap' }}>
                  {`REVIEW_HUB_URL=${hubOrigin}\nREVIEW_HUB_API_KEY=${justCreatedKey}`}
                </div>
                <div style={{ display: 'flex', gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
                  <button
                    type="button"
                    className="btn sm"
                    onClick={() => copyText('new-key', `REVIEW_HUB_URL=${hubOrigin}\nREVIEW_HUB_API_KEY=${justCreatedKey}`)}
                  >
                    {copiedId === 'new-key' ? <Check size={12} /> : <ClipboardCopy size={12} />}
                    {copiedId === 'new-key' ? 'Copied' : 'Copy env snippet'}
                  </button>
                  <button
                    type="button"
                    className="btn ghost sm"
                    onClick={() =>
                      copyText(
                        'agent-curl',
                        `curl -s -H "X-API-Key: ${justCreatedKey}" ${hubOrigin}/api/agent-guide`,
                      )
                    }
                  >
                    {copiedId === 'agent-curl' ? <Check size={12} /> : <ClipboardCopy size={12} />}
                    {copiedId === 'agent-curl' ? 'Copied' : 'Copy agent-guide curl'}
                  </button>
                </div>
              </div>
            )}
          </form>

          {isSiteAdmin && (
            <div style={{ marginBottom: 10 }}>
              <label className="option" style={{ display: 'inline-flex', fontSize: 12 }}>
                <input
                  type="checkbox"
                  checked={showAllKeys}
                  onChange={(e) => setShowAllKeys(e.target.checked)}
                />
                Show all users&apos; API keys (Site Admin)
              </label>
            </div>
          )}

          {keys.some((k) => k.unused) && (
            <div
              className="history-card"
              role="status"
              style={{ borderColor: '#554629', background: '#2a2519', marginBottom: 10, fontSize: 12.5 }}
            >
              {(() => {
                const n = keys.filter((k) => k.unused).length
                return n === 1
                  ? '1 key hasn’t been used in over 60 days.'
                  : `${n} keys haven’t been used in over 60 days.`
              })()}{' '}
              If no agent needs them any more, revoke them: an unused key is only a risk.
            </div>
          )}

          <div className="panel" style={{ overflowX: 'auto' }}>
            {keys.length === 0 ? (
              <div style={{ padding: 28, textAlign: 'center' }} className="muted">
                No Agent API keys yet. Generate one above to connect your AI agents.
              </div>
            ) : (
              <table className="table">
                <thead>
                  <tr>
                    <th>Name</th>
                    {isSiteAdmin && showAllKeys && <th>User</th>}
                    <th>Scope</th>
                    <th>Prefix</th>
                    <th>Last Used</th>
                    <th>Expires</th>
                    <th>Status</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {keys.map((k) => (
                    <tr key={k.id}>
                      <td><strong>{k.name}</strong></td>
                      {isSiteAdmin && showAllKeys && (
                        <td className="muted mono">@{k.owner_username || 'admin'}</td>
                      )}
                      <td>
                        <span className="pill mono">{k.project_slug || 'all owned games'}</span>
                      </td>
                      <td className="mono">{k.key_prefix}…</td>
                      <td className="muted">{k.last_used_at ? formatRelativeTime(k.last_used_at) : 'Never'}</td>
                      <td className="muted">
                        {k.expires_at
                          ? new Date(k.expires_at).toLocaleDateString(undefined, {
                              year: 'numeric',
                              month: 'short',
                              day: 'numeric',
                            })
                          : 'Never'}
                      </td>
                      <td>
                        {k.revoked ? (
                          <span className="pill red">Revoked</span>
                        ) : k.expired ? (
                          <span className="pill red">Expired</span>
                        ) : k.unused ? (
                          <span className="pill amber" title="Not used in over 60 days. Revoke it if no agent needs it.">
                            Unused 60+ days
                          </span>
                        ) : (
                          <span className="pill green">Active</span>
                        )}
                      </td>
                      <td style={{ textAlign: 'right' }}>
                        {!k.revoked && !k.expired && (
                          <button
                            className="btn ghost sm"
                            onClick={() => {
                              if (!window.confirm(`Revoke API key "${k.name}"? Agents using it will get 401.`)) return
                              runAction(async () => {
                                await api.revokeApiKey(k.id)
                                setJustCreatedKey('')
                                onFlash('API key revoked')
                                loadAll()
                              }, 'Could not revoke API key.')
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
            )}
          </div>
        </>
      ) : tab === 'shares' ? (
        <div className="panel" style={{ overflowX: 'auto' }}>
          {shares.length === 0 ? (
            <div style={{ padding: 28, textAlign: 'center' }} className="muted">
              No active share links on your games. Open any review and click <strong>Share</strong> to create one.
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
                        onClick={() => {
                          runAction(async () => {
                            await api.revokeShare(s.id)
                            onFlash('Share link revoked')
                            loadAll()
                          }, 'Could not revoke share link.')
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
      ) : tab === 'users' && isSiteAdmin ? (
        <>
          <form className="panel" style={{ padding: 16, marginBottom: 18 }} onSubmit={handleCreateUser}>
            <div className="eyebrow" style={{ marginBottom: 10 }}>Create Friend Account</div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <input
                required
                placeholder="username (e.g. alex)"
                value={newUser.username}
                onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
                style={{ padding: '7px 9px', minWidth: 140 }}
              />
              <input
                placeholder="Display name (e.g. Alex)"
                value={newUser.displayName}
                onChange={(e) => setNewUser({ ...newUser, displayName: e.target.value })}
                style={{ padding: '7px 9px', minWidth: 150 }}
              />
              <input
                required
                type="password"
                placeholder="Temporary password (15+ chars, they change it at first sign-in)"
                value={newUser.password}
                onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
                style={{ padding: '7px 9px', minWidth: 185 }}
              />
              <label className="option" style={{ fontSize: 12 }}>
                <input
                  type="checkbox"
                  checked={newUser.canCreateProjects}
                  onChange={(e) => setNewUser({ ...newUser, canCreateProjects: e.target.checked })}
                />
                Can create own games ({defaultQuotaMb} MB/game)
              </label>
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
                  <span className={`pill ${u.role === 'owner' ? 'green' : 'blue'}`}>
                    {u.role === 'owner' ? 'site admin' : u.can_create_projects ? 'creator' : 'friend'}
                  </span>
                  {(u.owned_projects?.length || 0) > 0 && (
                    <span className="pill">
                      {u.owned_projects!.length} game{u.owned_projects!.length === 1 ? '' : 's'} · {formatBytes(u.storage_used_bytes || 0)}
                    </span>
                  )}
                  {!u.active && <span className="pill red">Disabled</span>}
                  <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {u.role === 'friend' && (
                      <>
                        <button
                          className={`btn sm ${u.can_create_projects ? 'selected' : ''}`}
                          onClick={() =>
                            runAction(async () => {
                              await api.updateUser(u.id, { can_create_projects: !u.can_create_projects })
                              onFlash(
                                !u.can_create_projects
                                  ? `Enabled game creation & Agent API keys for @${u.username}`
                                  : `Disabled new game creation for @${u.username}`,
                              )
                              loadAll()
                            }, 'Could not update user permissions.')
                          }
                          title="Toggle whether this friend can create their own games and generate Agent API keys"
                        >
                          <Gamepad2 size={12} /> {u.can_create_projects ? 'Creator: ON' : 'Creator: OFF'}
                        </button>
                        {manageableProjects.length > 0 && (
                          <button
                            className="btn sm"
                            onClick={() =>
                              setGrantTarget({
                                userId: u.id,
                                scopeType: 'project',
                                projectSlug: manageableProjects[0]?.slug || '',
                                scopeValue: manageableProjects[0]?.slug || '',
                                permission: 'contributor',
                              })
                            }
                          >
                            <Plus size={12} /> Assign Role
                          </button>
                        )}
                        <button
                          className="btn ghost sm"
                          onClick={() => {
                            setResetPwUser(u)
                            setResetPwValue('')
                            setResetPwErr('')
                          }}
                        >
                          Reset PW
                        </button>
                        <button
                          className="btn ghost sm"
                          onClick={() =>
                            runAction(async () => {
                              await api.updateUser(u.id, { active: !u.active })
                              onFlash(u.active ? `Disabled @${u.username}` : `Re-enabled @${u.username}`)
                              loadAll()
                            }, 'Could not update user status.')
                          }
                        >
                          {u.active ? 'Disable' : 'Enable'}
                        </button>
                        <button
                          className="btn ghost sm"
                          onClick={() => {
                            if (!window.confirm(`Delete friend account @${u.username}?`)) return
                            runAction(async () => {
                              await api.deleteUser(u.id)
                              onFlash(`Deleted @${u.username}`)
                              loadAll()
                            }, 'Could not delete user.')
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
                        No shared grants yet — only sees games they own (if Creator is ON) or games granted to them.
                      </div>
                    ) : (
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        {u.grants.map((g) => (
                          <span className="pill" key={g.id} style={{ gap: 6 }}>
                            <strong>{g.scope_type}:</strong>{' '}
                            {g.scope_type === 'dept' ? `${g.project_slug}/${g.scope_value}` : g.scope_value}
                            <span className={`pill ${rolePillColor(g.permission)}`} style={{ padding: '0 5px' }}>
                              {formatRoleLabel(g.permission)}
                            </span>
                            <button
                              type="button"
                              style={{ background: 'none', border: 0, color: 'var(--muted)', padding: 0, display: 'inline-flex' }}
                              onClick={() => {
                                if (!g.id) return
                                const gid = g.id
                                runAction(async () => {
                                  await api.deleteGrant(gid)
                                  onFlash('Grant removed')
                                  loadAll()
                                }, 'Could not remove grant.')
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
                              const st = e.target.value as GrantScopeType
                              const firstProj = manageableProjects[0]
                              const defaultProj =
                                st === 'project' || st === 'dept'
                                  ? firstProj?.slug || ''
                                  : st === 'thread'
                                    ? uniqueThreads[0]?.project || ''
                                    : ownedReviews[0]?.project_slug || ''
                              const defaultVal =
                                st === 'project'
                                  ? defaultProj
                                  : st === 'dept'
                                    ? firstProj?.departments?.[0]?.id || 'art'
                                    : st === 'thread'
                                      ? uniqueThreads[0]?.thread || ''
                                      : ownedReviews[0]?.id || ''
                              setGrantTarget({
                                ...grantTarget,
                                scopeType: st,
                                projectSlug: defaultProj,
                                scopeValue: defaultVal,
                                permission: st !== 'project' && grantTarget.permission === 'co_owner' ? 'lead' : grantTarget.permission,
                              })
                            }}
                          >
                            <option value="project">Whole Game</option>
                            <option value="dept">Department</option>
                            <option value="thread">Thread / Work Order</option>
                            <option value="review">Single Review</option>
                          </select>

                          {grantTarget.scopeType === 'project' ? (
                            <select
                              value={grantTarget.scopeValue}
                              onChange={(e) => setGrantTarget({ ...grantTarget, projectSlug: e.target.value, scopeValue: e.target.value })}
                            >
                              {manageableProjects.map((p) => (
                                <option key={p.slug} value={p.slug}>{p.name}</option>
                              ))}
                            </select>
                          ) : grantTarget.scopeType === 'dept' ? (
                            <>
                              <select
                                value={grantTarget.projectSlug}
                                onChange={(e) => {
                                  const p = manageableProjects.find((x) => x.slug === e.target.value)
                                  setGrantTarget({
                                    ...grantTarget,
                                    projectSlug: e.target.value,
                                    scopeValue: p?.departments?.[0]?.id || 'art',
                                  })
                                }}
                              >
                                {manageableProjects.map((p) => (
                                  <option key={p.slug} value={p.slug}>{p.name}</option>
                                ))}
                              </select>
                              <select
                                value={grantTarget.scopeValue}
                                onChange={(e) => setGrantTarget({ ...grantTarget, scopeValue: e.target.value })}
                              >
                                {(() => {
                                  const depts = manageableProjects.find((x) => x.slug === grantTarget.projectSlug)?.departments
                                  return (depts && depts.length ? depts : DEFAULT_DEPARTMENTS).map((d) => (
                                    <option key={d.id} value={d.id}>
                                      {d.name} ({d.id})
                                    </option>
                                  ))
                                })()}
                              </select>
                            </>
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
                                const rv = ownedReviews.find((r) => r.id === e.target.value)
                                setGrantTarget({ ...grantTarget, projectSlug: rv?.project_slug || '', scopeValue: e.target.value })
                              }}
                              style={{ maxWidth: 280 }}
                            >
                              {ownedReviews.map((r) => (
                                <option key={r.id} value={r.id}>
                                  {r.work_order ? `[${r.work_order}] ` : ''}{r.title}
                                </option>
                              ))}
                            </select>
                          )}

                          <select
                            value={grantTarget.permission}
                            onChange={(e) => setGrantTarget({ ...grantTarget, permission: e.target.value as GrantPermission })}
                          >
                            {GRANT_ROLE_ORDER.filter((r) => !(grantTarget.scopeType !== 'project' && r === 'co_owner')).map((r) => (
                              <option key={r} value={r}>
                                {ROLE_DESCRIPTIONS[r].label} — {ROLE_DESCRIPTIONS[r].short}
                              </option>
                            ))}
                          </select>

                          <button type="submit" className="btn primary sm">Save Role</button>
                          <button type="button" className="btn ghost sm" onClick={() => setGrantTarget(null)}>Cancel</button>
                        </div>
                        <RoleDescriptionBox permission={grantTarget.permission} />
                      </form>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
          <RoleGuidePanel />
        </>
      ) : tab === 'storage' && isSiteAdmin ? (
        <>
          <BackupsPanel onFlash={onFlash} />
          <div className="kpis" style={{ marginBottom: 18 }}>
            <div className="kpi">Total Games<b className="mono">{adminProjects.length}</b></div>
            <div className="kpi">Server Media Used<b className="mono">{formatBytes(serverTotalBytes)}</b></div>
            <div className="kpi">Default Friend Quota<b className="mono">{defaultQuotaMb} MB</b></div>
            <div className="kpi">Max Single File<b className="mono">{maxFileMb} MB</b></div>
          </div>

          <div className="panel" style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Game</th>
                  <th>Owner</th>
                  <th className="num">Reviews</th>
                  <th>Storage Used</th>
                  <th className="num">Quota</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {adminProjects.map((p) => {
                  const pct =
                    p.storage_quota_mb > 0
                      ? Math.min(100, Math.round((p.storage_used_bytes / (p.storage_quota_mb * 1024 * 1024)) * 100))
                      : 0
                  return (
                    <tr key={p.slug}>
                      <td>
                        <strong>{p.name}</strong>
                        <div className="muted mono" style={{ fontSize: 11 }}>{p.slug}</div>
                      </td>
                      <td>
                        {p.owner_display_name}
                        {p.owner_username && <span className="muted mono"> (@{p.owner_username})</span>}
                      </td>
                      <td className="num mono">{p.review_count}</td>
                      <td style={{ minWidth: 160 }}>
                        <div className="mono" style={{ fontSize: 11.5 }}>{formatBytes(p.storage_used_bytes)}</div>
                        {p.storage_quota_mb > 0 && (
                          <div className="progress-track" style={{ height: 4, marginTop: 4 }}>
                            <div
                              className="progress-fill"
                              style={{
                                width: `${pct}%`,
                                background: pct >= 90 ? 'var(--red)' : pct >= 75 ? 'var(--amber)' : undefined,
                              }}
                            />
                          </div>
                        )}
                      </td>
                      <td className="num mono">
                        {p.storage_quota_mb > 0 ? `${p.storage_quota_mb} MB` : 'Unlimited'}
                      </td>
                      <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                        <button
                          className="btn sm"
                          style={{ marginRight: 6 }}
                          onClick={() => {
                            const raw = window.prompt(
                              `Storage quota in MB for "${p.name}" (enter 0 for unlimited):`,
                              String(p.storage_quota_mb),
                            )
                            if (raw === null) return
                            const trimmed = raw.trim()
                            if (!/^\d+$/.test(trimmed)) {
                              setErr('Quota must be a whole number of MB (or 0 for unlimited).')
                              return
                            }
                            const mb = Number.parseInt(trimmed, 10)
                            runAction(async () => {
                              await api.patchProject(p.slug, { storage_quota_mb: mb })
                              onFlash(`Updated quota for ${p.name} to ${mb === 0 ? 'Unlimited' : `${mb} MB`}`)
                              await onProjectsChanged()
                              loadAll()
                            }, 'Could not update storage quota.')
                          }}
                        >
                          Edit Quota
                        </button>
                        <button
                          className="btn ghost sm"
                          title="Delete game"
                          onClick={() => {
                            if (!window.confirm(`Permanently delete "${p.name}" (${p.slug}) and all its files?`)) return
                            runAction(async () => {
                              await api.deleteProject(p.slug)
                              onFlash(`Deleted ${p.name}`)
                              await onProjectsChanged()
                              loadAll()
                            }, 'Could not delete game.')
                          }}
                        >
                          <Trash2 size={12} />
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </>
      ) : null}

      <Modal
        open={Boolean(resetPwUser)}
        onClose={() => {
          if (!resetPwBusy) setResetPwUser(null)
        }}
        title={
          <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <KeyRound size={15} color="var(--orange)" /> Reset password for @{resetPwUser?.username}
          </span>
        }
        ariaLabel="Reset user password"
        busy={resetPwBusy}
        maxWidth={440}
      >
        <form onSubmit={handleResetPassword} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <p className="muted" style={{ fontSize: 12, margin: 0 }}>
            Set a temporary password ({MIN_PASSWORD_LEN}+ characters). They&apos;ll be asked to choose their own at
            next sign-in, and their active sessions will be signed out.
          </p>
          <label>
            Temporary password
            <input
              type="password"
              autoFocus
              required
              autoComplete="new-password"
              minLength={MIN_PASSWORD_LEN}
              maxLength={MAX_PASSWORD_LEN}
              value={resetPwValue}
              onChange={(e) => setResetPwValue(e.target.value)}
              placeholder={`${MIN_PASSWORD_LEN}+ characters`}
            />
          </label>
          {resetPwErr && (
            <div role="alert" style={{ color: 'var(--red)', fontSize: 12 }}>
              {resetPwErr}
            </div>
          )}
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
            <button type="button" className="btn ghost" disabled={resetPwBusy} onClick={() => setResetPwUser(null)}>
              Cancel
            </button>
            <button type="submit" className="btn primary" disabled={resetPwBusy || resetPwValue.length < MIN_PASSWORD_LEN}>
              {resetPwBusy ? 'Updating…' : 'Set temporary password'}
            </button>
          </div>
        </form>
      </Modal>
    </>
  )
}

function BackupsPanel({ onFlash }: { onFlash: (msg: string) => void }) {
  const [info, setInfo] = useState<BackupOverview | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    let active = true
    api
      .getBackups()
      .then((res) => {
        if (active) setInfo(res)
      })
      .catch((ex) => {
        if (active) setErr(errorMessage(ex, 'Could not load backup status.'))
      })
    return () => {
      active = false
    }
  }, [])

  const runNow = async () => {
    setBusy(true)
    setErr('')
    try {
      const res = await api.runBackup()
      setInfo(res)
      onFlash('Backup finished')
    } catch (ex) {
      setErr(errorMessage(ex, 'Backup failed'))
    } finally {
      setBusy(false)
    }
  }

  const last = info?.last
  return (
    <div className="panel" style={{ padding: 16, marginBottom: 18 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 8 }}>
        <div className="eyebrow" style={{ margin: 0 }}>Backups</div>
        {info?.enabled && (
          <button className="btn sm" style={{ marginLeft: 'auto' }} onClick={runNow} disabled={busy || info.running}>
            <HardDrive size={12} /> {busy || info.running ? 'Backing up…' : 'Back up now'}
          </button>
        )}
      </div>
      {!info ? (
        <p className="muted" style={{ fontSize: 12, margin: 0 }}>{err || 'Loading…'}</p>
      ) : !info.enabled ? (
        <p className="muted" style={{ fontSize: 12, margin: 0 }}>
          Automatic backups are off. Set <code>REVIEW_HUB_BACKUP_DIR</code> to a folder outside the data folder to turn them on.
        </p>
      ) : (
        <div style={{ display: 'grid', gap: 6, fontSize: 12 }}>
          <div>
            Every night at {String(info.hour ?? 3).padStart(2, '0')}:00, keeping {info.keep_daily} daily and {info.keep_weekly} weekly
            copies in <code>{info.dir}</code>. {info.backups.length} kept, {formatBytes(info.total_bytes || 0)} on disk.
          </div>
          {last ? (
            last.ok ? (
              <div style={{ color: 'var(--green)' }}>
                Last backup {last.finished_at?.replace('T', ' ')} ({last.reason}): {last.files} files,{' '}
                {formatBytes(last.bytes_copied || 0)} copied, the rest unchanged and linked, {last.seconds}s.
              </div>
            ) : (
              <div style={{ color: 'var(--red)' }}>
                Last backup FAILED {last.finished_at?.replace('T', ' ')}: {last.error}
              </div>
            )
          ) : (
            <div className="muted">No backup yet.</div>
          )}
          {err && <div style={{ color: 'var(--red)' }}>{err}</div>}
        </div>
      )}
    </div>
  )
}

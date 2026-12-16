import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Box,
  Check,
  ChevronDown,
  ChevronRight,
  CircleHelp,
  ClipboardCopy,
  ClipboardList,
  Clock3,
  Columns2,
  FileText,
  Film,
  Grid2X2,
  Image as ImageIcon,
  Inbox,
  KeyRound,
  Layers,
  LayoutDashboard,
  List,
  Lock,
  LogOut,
  MonitorSmartphone,
  Menu,
  MessageCircle,
  Music,
  Plus,
  RefreshCw,
  Search,
  Send,
  Shield,
  Users,
  Sparkles,
  Ticket,
  Trash2,
  X,
} from 'lucide-react'
import type {
  AuthState,
  CommunitySeed,
  DecisionItem,
  ProjectOverviewPayload,
  ProjectSummary,
  ReviewSummary,
  TicketItem,
} from './types'
import {
  api,
  canCommentPerm,
  canContributePerm,
  canDecidePerm,
  formatBytes,
  formatRelativeTime,
  formatRoleLabel,
  formatStatusLabel,
  statusPillClass,
} from './api'
import { copyTextToClipboard, errorMessage } from './utils'
import { ReviewDetail } from './components/ReviewDetail'
import { communitySeedFor, shareablesFor } from './communityShare'
import { CommunityComposer, CommunityView } from './components/CommunityView'
import { BoardView } from './components/BoardView'
import { TicketModal } from './components/TicketModal'
import { CommandPalette } from './components/CommandPalette'
import { AuthScreen } from './components/AuthScreen'
import { AdminView } from './components/AdminView'
import { PasswordModal } from './components/PasswordModal'
import { DevicesModal } from './components/DevicesModal'
import { ReplyThread } from './components/ReplyThread'
import { NotificationBell } from './components/NotificationBell'

type ViewId = 'needs' | 'reviews' | 'board' | 'tickets' | 'admin' | 'community'
type SortId = 'newest' | 'attention' | 'updated' | 'work_order' | 'redlines'

interface RouteState {
  projectSlug: string
  view: ViewId
  selectedReviewId: string | null
  deptFilter: string
}

function readRouteFromUrl(): RouteState {
  const qs = new URLSearchParams(window.location.search)
  const v = qs.get('view')
  const view: ViewId =
    v === 'reviews' || v === 'board' || v === 'tickets' || v === 'needs' || v === 'admin' || v === 'community' ? v : 'needs'
  return {
    projectSlug: qs.get('project') || '',
    view,
    selectedReviewId: qs.get('review'),
    deptFilter: qs.get('dept') || '',
  }
}

function buildUrlFromRoute(r: RouteState): string {
  const qs = new URLSearchParams()
  if (r.projectSlug) qs.set('project', r.projectSlug)
  if (r.selectedReviewId) {
    qs.set('review', r.selectedReviewId)
  } else {
    if (r.view !== 'needs') qs.set('view', r.view)
    if (r.view === 'reviews' && r.deptFilter) qs.set('dept', r.deptFilter)
  }
  return qs.toString() ? `/?${qs.toString()}` : '/'
}

// Everything the human answers is a review. The board's "review" and "stuck" items are
// plain rows (no answer box): a review row opens the review, a stuck row is a warning.
// Older "decision"/"proposal" items already stored still render as QuickDecisionCard.
const ROW_KINDS: DecisionItem['kind'][] = ['review', 'stuck']

function NeedsYouRow({ item, onOpenReview }: { item: DecisionItem; onOpenReview: (reviewId: string) => void }) {
  const stuck = item.kind === 'stuck'
  return (
    <div className="queue-row">
      <div className={`queue-icon${stuck ? ' stuck' : ''}`}>{stuck ? <CircleHelp size={15} /> : <Inbox size={15} />}</div>
      <div style={{ minWidth: 0, flex: 1 }}>
        <div className="row-title">{item.title}</div>
        <div className="row-meta">
          <span className={`pill ${stuck ? 'red' : 'amber'}`}>{stuck ? 'Stuck' : 'Review'}</span>
          {item.ref_id && <span className="mono">{item.ref_id}</span>}
          {item.why && <span>{item.why}</span>}
        </div>
      </div>
      {item.review_id && (
        <div className="row-actions">
          <button className="btn sm" onClick={() => onOpenReview(item.review_id)}>
            Open review <ArrowRight size={12} />
          </button>
        </div>
      )}
    </div>
  )
}

function QuickDecisionCard({
  item,
  onAnswered,
  onOpenReview,
}: {
  item: DecisionItem
  onAnswered: (msg: string) => void
  onOpenReview: (reviewId: string) => void
}) {
  const defaultOpts =
    item.kind === 'proposal' && item.options.length === 0
      ? ['Approve', 'Decline']
      : item.kind === 'review' && item.options.length === 0
        ? ['Looks good', 'Changes needed']
        : item.options
  const initChoice =
    item.proposal_index >= 0 && defaultOpts[item.proposal_index]
      ? defaultOpts[item.proposal_index]
      : defaultOpts.length > 0
        ? ''
        : '__other'

  const [choice, setChoice] = useState(initChoice)
  const [other, setOther] = useState('')
  const [comment, setComment] = useState('')
  const [powWow, setPowWow] = useState(false)
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    setChoice(initChoice)
    setOther('')
    setComment('')
    setPowWow(false)
    setErr('')
  }, [item.id, initChoice])

  const submit = async () => {
    const ans = powWow ? 'POW WOW' : choice === '__other' ? other.trim() : choice
    if (!powWow && !ans) return
    setSaving(true)
    setErr('')
    try {
      await api.answerDecision(item.id, { answer: ans, comment: comment.trim(), pow_wow: powWow })
      onAnswered(powWow ? 'Moved to Pow Wow queue' : 'Decision saved')
    } catch (ex) {
      setErr(errorMessage(ex, 'Could not save decision.'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="decision-card">
      <div className="row-meta" style={{ marginBottom: 6 }}>
        <span className={`pill ${item.kind === 'stuck' ? 'red' : item.kind === 'proposal' ? 'blue' : 'amber'}`}>
          {item.kind === 'proposal' ? 'Toolkit Proposal' : item.kind === 'stuck' ? 'Stuck' : 'Decision'}
        </span>
        {item.ref_id && <span className="pill mono">{item.ref_id}</span>}
        {item.why && <span>{item.why}</span>}
        {item.review_id && (
          <button className="btn ghost sm" style={{ marginLeft: 'auto' }} onClick={() => onOpenReview(item.review_id)}>
            Open review <ArrowRight size={11} />
          </button>
        )}
      </div>
      <div className="row-title">{item.title}</div>

      <div className="decision-opts" style={{ opacity: powWow ? 0.35 : 1, pointerEvents: powWow ? 'none' : 'auto' }}>
        {defaultOpts.map((opt, idx) => (
          <label className="option" key={idx}>
            <input
              type="radio"
              name={`dec-${item.id}`}
              checked={choice === opt}
              onChange={() => setChoice(opt)}
            />
            <span>
              {opt}{' '}
              {idx === item.proposal_index && <span className="pill green" style={{ marginLeft: 4 }}>Proposed</span>}
            </span>
          </label>
        ))}
        {defaultOpts.length > 0 ? (
          <label className="option">
            <input
              type="radio"
              name={`dec-${item.id}`}
              checked={choice === '__other'}
              onChange={() => setChoice('__other')}
            />
            <span>Other</span>
            {choice === '__other' && (
              <input
                type="text"
                placeholder="Type your decision..."
                value={other}
                onChange={(e) => setOther(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault()
                    submit()
                  }
                }}
                style={{ flex: 1, marginLeft: 6, padding: '4px 8px', fontSize: 12 }}
              />
            )}
          </label>
        ) : (
          <input
            type="text"
            placeholder="Write your reply..."
            value={other}
            onChange={(e) => {
              setChoice('__other')
              setOther(e.target.value)
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                submit()
              }
            }}
            style={{ padding: '7px 9px', fontSize: 12 }}
          />
        )}
      </div>

      <div className="decision-foot">
        <input
          type="text"
          placeholder="Optional comment..."
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              submit()
            }
          }}
        />
        <label className="option" style={{ color: '#e8be63', fontWeight: 600 }}>
          <input type="checkbox" checked={powWow} onChange={(e) => setPowWow(e.target.checked)} />
          Pow Wow
        </label>
        <button
          className="btn primary sm"
          disabled={saving || (!powWow && (choice === '__other' ? !other.trim() : !choice))}
          onClick={submit}
        >
          {saving ? 'Saving…' : 'Save'} <ArrowRight size={12} />
        </button>
      </div>
      {err && <div style={{ color: 'var(--red)', fontSize: 11.5, marginTop: 6 }}>Save failed: {err}</div>}
    </div>
  )
}

function MediaPlaceholderIcon({ r }: { r: ReviewSummary }) {
  if (r.thumb_kind === 'video' || r.media_kinds.includes('video')) return <Film size={20} />
  if (r.media_kinds.includes('audio')) return <Music size={20} />
  if (r.media_kinds.includes('model3d')) return <Box size={20} />
  if (r.media_count === 0 && r.attachment_count > 0) return <FileText size={20} />
  return <ImageIcon size={20} />
}

export default function App() {
  const initialRoute = useMemo(() => readRouteFromUrl(), [])
  const [auth, setAuth] = useState<AuthState | null>(null)
  const [authLoading, setAuthLoading] = useState(true)
  const [shareError, setShareError] = useState('')

  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [projectsLoaded, setProjectsLoaded] = useState(false)
  const [projectSlug, setProjectSlug] = useState<string>(initialRoute.projectSlug)
  const [view, setView] = useState<ViewId>(initialRoute.view)
  const [selectedReviewId, setSelectedReviewId] = useState<string | null>(initialRoute.selectedReviewId)
  const [deptFilter, setDeptFilter] = useState(initialRoute.deptFilter)
  const [triage, setTriage] = useState(false)
  const [triageSkipped, setTriageSkipped] = useState<string[]>([])

  const [overview, setOverview] = useState<ProjectOverviewPayload | null>(null)
  const [reviews, setReviews] = useState<ReviewSummary[]>([])
  const [tickets, setTickets] = useState<TicketItem[]>([])
  const [connectionErr, setConnectionErr] = useState('')
  const [sseStatus, setSseStatus] = useState<'connecting' | 'connected' | 'error'>('connecting')

  // Library filters & display modes
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [agentFilter, setAgentFilter] = useState('')
  const [hideSuperseded, setHideSuperseded] = useState(true)
  const [groupedByThread, setGroupedByThread] = useState(true)
  const [libraryLayout, setLibraryLayout] = useState<'grid' | 'list'>('grid')
  const [sortBy, setSortBy] = useState<SortId>('newest')
  const [showRecent, setShowRecent] = useState(true)

  // Tickets view filters & screenshot preview
  const [ticketSearch, setTicketSearch] = useState('')
  const [ticketStatusFilter, setTicketStatusFilter] = useState('all')
  const [ticketPriorityFilter, setTicketPriorityFilter] = useState('all')
  const [ticketAreaFilter, setTicketAreaFilter] = useState('')
  const [previewTicketShot, setPreviewTicketShot] = useState<string | null>(null)

  // Refresh keys for child views
  const [boardRefreshKey, setBoardRefreshKey] = useState(0)
  const [detailRefreshKey, setDetailRefreshKey] = useState(0)

  // Modals & drawers
  const [passwordOpen, setPasswordOpen] = useState(false)
  const [passwordLater, setPasswordLater] = useState(false)
  const [devicesOpen, setDevicesOpen] = useState(false)
  const [notifRefreshKey, setNotifRefreshKey] = useState(0)
  const [communityRefreshKey, setCommunityRefreshKey] = useState(0)
  const [composer, setComposer] = useState<{
    open: boolean
    seed?: CommunitySeed
  }>({ open: false })
  const [ticketModalCtx, setTicketModalCtx] = useState<{
    open: boolean
    mediaFilename?: string
    detailsPrefix?: string
  }>({ open: false })
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [notice, setNotice] = useState<{ msg: string; actionLabel?: string; onAction?: () => void } | null>(null)

  const projectSlugRef = useRef(projectSlug)
  projectSlugRef.current = projectSlug
  const isPopStateRef = useRef(false)
  const hasMountedRef = useRef(false)
  const workspaceSeqRef = useRef(0)
  const workspaceAbortRef = useRef<AbortController | null>(null)
  const sseConnectedOnceRef = useRef(false)

  const flash = useCallback((msg: string, actionLabel?: string, onAction?: () => void) => {
    const obj = { msg, actionLabel, onAction }
    setNotice(obj)
    window.setTimeout(() => setNotice((cur) => (cur === obj ? null : cur)), actionLabel ? 6500 : 3200)
  }, [])

  // Bootstrap auth (handles ?share=<token> redemption OR cookie session check)
  useEffect(() => {
    let active = true
    const init = async () => {
      setAuthLoading(true)
      const qs = new URLSearchParams(window.location.search)
      const shareToken = qs.get('share')
      if (shareToken) {
        try {
          const res = await api.redeemShare(shareToken)
          if (!active) return
          setAuth(res.actor)
          setShareError('')
          if (res.target.project_slug) setProjectSlug(res.target.project_slug)
          if (res.target.review_id) {
            setSelectedReviewId(res.target.review_id)
          } else {
            setView('reviews')
          }
          setAuthLoading(false)
          return
        } catch (ex) {
          if (!active) return
          setShareError(String(ex).replace(/^Error:\s*\d+:\s*/, ''))
        }
      }
      try {
        const me = await api.getMe()
        if (!active) return
        setAuth(me)
        if (me.authenticated && !me.is_privileged && initialRoute.view === 'needs' && !initialRoute.selectedReviewId) {
          setView('reviews')
        }
      } catch (ex) {
        if (!active) return
        setConnectionErr(`Cannot reach Review Hub API: ${ex}`)
      } finally {
        if (active) setAuthLoading(false)
      }
    }
    init()
    return () => {
      active = false
    }
  }, [initialRoute.view, initialRoute.selectedReviewId])

  const isSignedIn = Boolean(auth && auth.authenticated && !auth.needs_setup)
  const isSiteAdmin = Boolean((auth?.is_site_admin || auth?.is_owner) && isSignedIn)
  const canCreateProjects = Boolean((auth?.can_create_projects || isSiteAdmin) && isSignedIn)
  const ownedProjects = useMemo(() => projects.filter((p) => p.my_permission === 'owner'), [projects])
  const sharedProjects = useMemo(() => projects.filter((p) => p.my_permission !== 'owner'), [projects])
  const hasOwnedProjects = ownedProjects.length > 0 || (auth?.owned_projects?.length || 0) > 0 || isSiteAdmin
  const hasTeamProjects =
    hasOwnedProjects ||
    projects.some((p) => canContributePerm(p.my_permission)) ||
    (auth?.team_projects?.length || 0) > 0
  const canManageAccess =
    isSiteAdmin ||
    canCreateProjects ||
    hasOwnedProjects ||
    Boolean(auth?.can_use_api_keys) ||
    (auth?.manageable_projects?.length || 0) > 0 ||
    hasTeamProjects

  const activeProject = projects.find((p) => p.slug === projectSlug)
  const activePerm =
    projectSlug === 'all'
      ? hasOwnedProjects
        ? 'owner'
        : hasTeamProjects
          ? 'contributor'
          : 'viewer'
      : activeProject?.my_permission || overview?.project.my_permission || (isSiteAdmin ? 'owner' : 'viewer')
  const isActiveProjectOwner = canDecidePerm(activePerm) || (projectSlug === 'all' && hasOwnedProjects)
  const isActiveProjectTeam = canContributePerm(activePerm) || isActiveProjectOwner
  const canSubmitTicketOnActiveProject =
    isActiveProjectTeam ||
    activePerm === 'commenter' ||
    activePerm === 'trusted' ||
    (auth?.kind === 'share' && auth.share?.permission === 'commenter')

  // If user switches to a friend's game while on a team-only view, switch cleanly to reviews
  useEffect(() => {
    if (!isSignedIn || !projectSlug || !projectsLoaded) return
    if (!isActiveProjectTeam && (view === 'needs' || view === 'board')) {
      setView('reviews')
    }
    if (!canManageAccess && view === 'admin') {
      setView('reviews')
    }
  }, [isSignedIn, projectSlug, projectsLoaded, isActiveProjectTeam, canManageAccess, view])

  // Real browser history (pushState + popstate so Back/Forward work naturally!)
  useEffect(() => {
    if (!isSignedIn) return
    const nextUrl = buildUrlFromRoute({ projectSlug, view, selectedReviewId, deptFilter })
    const curUrl = window.location.pathname + window.location.search
    if (!hasMountedRef.current) {
      hasMountedRef.current = true
      window.history.replaceState(null, '', nextUrl)
      return
    }
    if (isPopStateRef.current) {
      isPopStateRef.current = false
      return
    }
    if (nextUrl !== curUrl) {
      window.history.pushState(null, '', nextUrl)
    }
  }, [isSignedIn, projectSlug, selectedReviewId, view, deptFilter])

  useEffect(() => {
    const onPop = () => {
      isPopStateRef.current = true
      const r = readRouteFromUrl()
      if (r.projectSlug) setProjectSlug(r.projectSlug)
      setView(r.view)
      setSelectedReviewId(r.selectedReviewId)
      setDeptFilter(r.deptFilter)
      setTriage(false)
      // Ensure the flag cannot get stuck true if popped state matched current React state
      Promise.resolve().then(() => {
        isPopStateRef.current = false
      })
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  const loadProjects = useCallback(async () => {
    if (!isSignedIn) return
    try {
      const res = await api.getProjects()
      setProjects(res.projects)
      setProjectsLoaded(true)
      setProjectSlug((cur) => {
        if (cur && (cur === 'all' || res.projects.some((p) => p.slug === cur))) return cur
        return res.projects[0]?.slug || (isSiteAdmin ? 'all' : '')
      })
      setConnectionErr('')
    } catch (ex) {
      setConnectionErr(`Cannot reach Review Hub API: ${errorMessage(ex, 'Connection failed')}`)
    }
  }, [isSignedIn, isSiteAdmin])

  const loadWorkspace = useCallback(
    async (slug: string) => {
      if (!slug || !isSignedIn) return
      const seq = ++workspaceSeqRef.current
      workspaceAbortRef.current?.abort()
      const ctrl = new AbortController()
      workspaceAbortRef.current = ctrl
      try {
        const [ov, rv, tk] = await Promise.all([
          api.getOverview(slug, ctrl.signal).catch(() => null),
          api.getReviews({ project: slug }, ctrl.signal),
          api.getTickets(slug).catch(() => ({ tickets: [] as TicketItem[] })),
        ])
        if (seq !== workspaceSeqRef.current || ctrl.signal.aborted) return
        setOverview(ov)
        setReviews(rv.reviews)
        setTickets(tk.tickets)
        setConnectionErr('')
      } catch (ex) {
        if (ctrl.signal.aborted || seq !== workspaceSeqRef.current) return
        setConnectionErr(`Workspace sync failed: ${errorMessage(ex, 'Request failed')}`)
      }
    },
    [isSignedIn],
  )

  useEffect(() => {
    if (isSignedIn) loadProjects()
  }, [isSignedIn, loadProjects])

  useEffect(() => {
    if (isSignedIn && projectSlug) loadWorkspace(projectSlug)
    return () => {
      workspaceAbortRef.current?.abort()
    }
  }, [isSignedIn, projectSlug, loadWorkspace])

  const loadProjectsRef = useRef(loadProjects)
  loadProjectsRef.current = loadProjects
  const loadWorkspaceRef = useRef(loadWorkspace)
  loadWorkspaceRef.current = loadWorkspace
  const flashRef = useRef(flash)
  flashRef.current = flash

  // Single persistent SSE connection with debounced reloads & reconnect notification sync
  useEffect(() => {
    if (!isSignedIn) return
    setSseStatus('connecting')
    sseConnectedOnceRef.current = false
    let reloadTimer: number | null = null
    let pendingWorkspaceReload = false

    const scheduleReload = (needsWorkspace: boolean) => {
      if (needsWorkspace) pendingWorkspaceReload = true
      if (reloadTimer !== null) return
      reloadTimer = window.setTimeout(() => {
        reloadTimer = null
        const doWorkspace = pendingWorkspaceReload
        pendingWorkspaceReload = false
        loadProjectsRef.current()
        if (doWorkspace) {
          if (projectSlugRef.current) loadWorkspaceRef.current(projectSlugRef.current)
          setBoardRefreshKey((n) => n + 1)
          setDetailRefreshKey((n) => n + 1)
        }
      }, 250)
    }

    const es = new EventSource('/api/events')
    es.onopen = () => setSseStatus('connected')
    es.onerror = () => setSseStatus('error')
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data)
        if (msg.type === 'connected') {
          setSseStatus('connected')
          if (sseConnectedOnceRef.current) {
            setNotifRefreshKey((n) => n + 1)
            scheduleReload(true)
          }
          sseConnectedOnceRef.current = true
          return
        }
        if (msg.type === 'community_updated') {
          setCommunityRefreshKey((n) => n + 1)
          return
        }
        if (msg.type === 'notification') {
          setNotifRefreshKey((n) => n + 1)
          return
        }
        if (msg.type) {
          const relevantToCurrent =
            !msg.project_slug ||
            !projectSlugRef.current ||
            projectSlugRef.current === 'all' ||
            msg.project_slug === projectSlugRef.current
          scheduleReload(relevantToCurrent)
          if (msg.type === 'review_created' && msg.review_id) {
            flashRef.current(`New review: ${msg.title || msg.review_id}`, 'Open →', () => {
              if (msg.project_slug && projectSlugRef.current !== 'all') {
                setProjectSlug(msg.project_slug)
              }
              setSelectedReviewId(msg.review_id)
              setTriage(false)
            })
          }
        }
      } catch {
        // ignore keepalives
      }
    }
    return () => {
      if (reloadTimer !== null) window.clearTimeout(reloadTimer)
      es.close()
    }
  }, [isSignedIn])

  // Global Cmd+K / Ctrl+K command palette shortcut (only when signed in & owner)
  useEffect(() => {
    if (!isSignedIn || !isActiveProjectOwner) return
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setPaletteOpen((o) => !o)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [isSignedIn, isActiveProjectOwner])

  // Escape closes ticket screenshot preview modal
  useEffect(() => {
    if (!previewTicketShot) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPreviewTicketShot(null)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [previewTicketShot])

  const projectName =
    projectSlug === 'all' ? 'My Games' : activeProject?.name || overview?.project.name || projectSlug || 'Review Hub'
  // Needs You: share a waiting review's pictures and clips to the Community Hub without opening it
  const shareReviewToCommunity = async (rid: string) => {
    try {
      const data = await api.getReview(rid)
      const visual = data.media.filter((m) => m.kind === 'image' || m.kind === 'video')
      const selected = visual.length
        ? visual.map((m) => `media:${m.id}`)
        : shareablesFor(data).slice(0, 1).map((x) => `${x.source}:${x.id}`)
      const game = projects.find((p) => p.slug === data.review.project_slug)?.name || projectName
      setComposer({ open: true, seed: communitySeedFor(data, game, selected) })
    } catch (err) {
      flash(err instanceof Error ? err.message : 'Could not load that review')
    }
  }
  const activeStorageUsed = activeProject?.storage_used_bytes ?? overview?.project.storage_used_bytes ?? 0
  const activeStorageQuotaMb = activeProject?.storage_quota_mb ?? overview?.project.storage_quota_mb ?? 0
  const storagePct =
    activeStorageQuotaMb > 0 ? Math.min(100, Math.round((activeStorageUsed / (activeStorageQuotaMb * 1024 * 1024)) * 100)) : 0
  const departments = overview?.departments || []
  const deptDefs = useMemo(
    () => departments.map((d) => ({ id: d.id, name: d.name, agents: d.agents })),
    [departments],
  )
  const deptName = useCallback(
    (id: string) => departments.find((d) => d.id === id)?.name || id,
    [departments],
  )

  const waitingReviews = overview?.reviews_waiting || []
  const needsCount = overview?.counts.needs_you || 0
  const waitingIds = new Set(waitingReviews.map((r) => r.id))
  const boardItems = overview?.quick_decisions || []
  const otherRows = boardItems.filter(
    (d) => ROW_KINDS.includes(d.kind) && !(d.kind === 'review' && d.review_id && waitingIds.has(d.review_id)),
  )
  const legacyDecisions = boardItems.filter((d) => !ROW_KINDS.includes(d.kind))

  // Dynamic browser tab title with live Needs-You count
  useEffect(() => {
    const prefix = needsCount > 0 ? `(${needsCount}) ` : ''
    document.title = `${prefix}${projectName} · Review Hub`
  }, [needsCount, projectName])

  const openReview = (id: string, fromTriage = false) => {
    setSelectedReviewId(id)
    setTriage(fromTriage)
    if (fromTriage) setTriageSkipped([])
    setMobileMenuOpen(false)
  }

  const refreshAll = useCallback(
    async (msg?: string) => {
      if (msg) flash(msg)
      await loadProjects()
      if (projectSlug) await loadWorkspace(projectSlug)
      setBoardRefreshKey((n) => n + 1)
    },
    [flash, loadProjects, loadWorkspace, projectSlug],
  )

  const handleTriageNext = async () => {
    if (!projectSlug) return
    try {
      const ov = await api.getOverview(projectSlug)
      setOverview(ov)
      const remaining = ov.reviews_waiting.filter((r) => r.id !== selectedReviewId)
      const unskipped = remaining.filter((r) => !triageSkipped.includes(r.id))
      const next = unskipped[0] || remaining[0]
      if (next) {
        setSelectedReviewId(next.id)
      } else {
        setSelectedReviewId(null)
        setTriage(false)
        setTriageSkipped([])
        setView('needs')
        flash('Triage queue cleared!')
      }
      loadProjects()
    } catch (ex) {
      flash(errorMessage(ex, 'Could not load next review.'))
    }
  }

  const handleTriageSkip = () => {
    if (!selectedReviewId || waitingReviews.length <= 1) return
    const nextSkipped = Array.from(new Set([...triageSkipped, selectedReviewId]))
    setTriageSkipped(nextSkipped)
    const unskipped = waitingReviews.filter((r) => !nextSkipped.includes(r.id))
    if (unskipped.length > 0) {
      setSelectedReviewId(unskipped[0].id)
    } else {
      // Wrap around cleanly
      setTriageSkipped([selectedReviewId])
      const other = waitingReviews.find((r) => r.id !== selectedReviewId)
      if (other) setSelectedReviewId(other.id)
    }
  }

  const copyPowWowReviewPrompt = async (r: ReviewSummary) => {
    const pwQs =
      r.latest_feedback?.answers
        .filter((a) => a.pow_wow)
        .map((a) => `- ${a.question}${a.comment ? ` (${a.comment})` : ''}`) || []
    const text = [
      `Pow wow on review ${r.id} (${r.title}):`,
      ...(pwQs.length ? pwQs : ['(Flagged for discussion)']),
    ].join('\n')
    const ok = await copyTextToClipboard(text)
    flash(ok ? 'Pow Wow prompt copied to clipboard' : 'Could not copy to clipboard')
  }

  const agents = useMemo(
    () => Array.from(new Set(reviews.map((r) => r.agent).filter(Boolean))).sort(),
    [reviews],
  )

  // Group into threads FIRST, then filter—so round pills stay intact even when filtering by status!
  const displayCards = useMemo(() => {
    const needle = search.trim().toLowerCase()
    const matchesSearch = (r: ReviewSummary) => {
      if (!needle) return true
      const qText = (r.questions || []).map((x) => `${x.q} ${x.options.join(' ')}`).join(' ')
      return `${r.title} ${r.id} ${r.work_order} ${r.dept} ${r.agent} ${r.note} ${r.thread_key} ${qText}`
        .toLowerCase()
        .includes(needle)
    }
    const matchesReview = (r: ReviewSummary) => {
      if (statusFilter === 'all' && hideSuperseded && r.status === 'superseded') return false
      if (statusFilter !== 'all' && r.status !== statusFilter) return false
      if (deptFilter && r.dept !== deptFilter) return false
      if (agentFilter && r.agent !== agentFilter) return false
      return matchesSearch(r)
    }

    let cards: Array<{ lead: ReviewSummary; rounds: ReviewSummary[] }>
    if (!groupedByThread) {
      cards = reviews.filter(matchesReview).map((r) => ({ lead: r, rounds: [r] }))
    } else {
      const byKey = new Map<string, ReviewSummary[]>()
      const order: string[] = []
      for (const r of reviews) {
        const key = r.thread_key ? `thread:${r.project_slug}:${r.thread_key}` : `single:${r.id}`
        if (!byKey.has(key)) {
          byKey.set(key, [])
          order.push(key)
        }
        byKey.get(key)!.push(r)
      }
      cards = []
      for (const k of order) {
        const rounds = byKey.get(k)!
        const lead = rounds[0]
        if (deptFilter && lead.dept !== deptFilter) continue
        if (agentFilter && !rounds.some((r) => r.agent === agentFilter)) continue
        if (statusFilter === 'all' && hideSuperseded && lead.status === 'superseded') continue
        if (statusFilter !== 'all' && !rounds.some((r) => r.status === statusFilter)) continue
        if (needle && !rounds.some(matchesSearch)) continue
        // If filtering by a specific status, prefer showing the matching round as lead
        const displayLead = statusFilter !== 'all' ? rounds.find((r) => r.status === statusFilter) || lead : lead
        cards.push({ lead: displayLead, rounds })
      }
    }

    const attnRank = (s: string) =>
      s === 'needs_review' ? 0 : s === 'pow_wow' ? 1 : s === 'changes_requested' ? 2 : s === 'answered' ? 3 : 4

    cards.sort((a, b) => {
      if (sortBy === 'attention') {
        return attnRank(a.lead.status) - attnRank(b.lead.status) || b.lead.created_at.localeCompare(a.lead.created_at)
      }
      if (sortBy === 'updated') return b.lead.updated_at.localeCompare(a.lead.updated_at)
      if (sortBy === 'work_order') {
        return (a.lead.work_order || 'ZZZ').localeCompare(b.lead.work_order || 'ZZZ')
      }
      if (sortBy === 'redlines') {
        return b.lead.redline_count - a.lead.redline_count || b.lead.created_at.localeCompare(a.lead.created_at)
      }
      return b.lead.created_at.localeCompare(a.lead.created_at)
    })
    return cards
  }, [reviews, groupedByThread, statusFilter, hideSuperseded, deptFilter, agentFilter, search, sortBy])

  const filteredTickets = useMemo(() => {
    const q = ticketSearch.trim().toLowerCase()
    return tickets.filter((t) => {
      if (ticketStatusFilter !== 'all' && t.status !== ticketStatusFilter) return false
      if (ticketPriorityFilter !== 'all' && t.priority !== ticketPriorityFilter) return false
      if (ticketAreaFilter && t.area !== ticketAreaFilter) return false
      if (q && !`${t.id} ${t.title} ${t.details} ${t.area} ${t.type} ${t.filed_as} ${t.review_id} ${t.author_name || ''}`.toLowerCase().includes(q)) {
        return false
      }
      return true
    })
  }, [tickets, ticketSearch, ticketStatusFilter, ticketPriorityFilter, ticketAreaFilter])

  const projectMilestones = useMemo(() => {
    const ms = new Set<string>()
    if (overview?.project.milestone) ms.add(overview.project.milestone)
    for (const d of departments) {
      for (const k of Object.keys(d.board?.by_milestone || {})) ms.add(k)
    }
    return Array.from(ms).sort()
  }, [overview, departments])

  const selectedSummary = reviews.find((r) => r.id === selectedReviewId)

  const navigateView = (nextView: ViewId) => {
    setView(nextView)
    setSelectedReviewId(null)
    setTriage(false)
    if (nextView === 'reviews') setDeptFilter('')
    setMobileMenuOpen(false)
  }

  const handleLogout = async () => {
    workspaceAbortRef.current?.abort()
    await api.logout().catch(() => {})
    setProjects([])
    setProjectsLoaded(false)
    setProjectSlug('')
    setReviews([])
    setTickets([])
    setOverview(null)
    setSelectedReviewId(null)
    setDeptFilter('')
    setTriage(false)
    setTriageSkipped([])
    setPasswordOpen(false)
    setPasswordLater(false)
    setDevicesOpen(false)
    setPaletteOpen(false)
    setComposer({ open: false })
    setTicketModalCtx({ open: false })
    setPreviewTicketShot(null)
    setConnectionErr('')
    const me = await api.getMe().catch(() => null)
    setAuth(me)
  }

  // Gate rendering AFTER all hooks!
  if (authLoading) {
    return (
      <div className="auth-shell">
        <p className="muted">Loading Review Hub…</p>
      </div>
    )
  }

  if (!auth || auth.needs_setup || !auth.authenticated) {
    return (
      <AuthScreen
        needsSetup={Boolean(auth?.needs_setup)}
        shareError={shareError}
        onAuthenticated={(actor) => {
          setAuth(actor)
          setShareError('')
          if (!actor.is_privileged) setView('reviews')
        }}
      />
    )
  }

  return (
    <div className="app">
      {/* Mobile drawer backdrop */}
      {mobileMenuOpen && (
        <div className="mobile-drawer-backdrop" onClick={() => setMobileMenuOpen(false)} />
      )}

      {/* Sidebar */}
      <aside className={`sidebar ${mobileMenuOpen ? 'open' : ''}`}>
        <div className="brand">
          <span className="brand-mark">R</span>
          <span className="brand-name">Review<span className="brand-studio">STUDIO</span></span>
          <button
            className="btn ghost sm mobile-only"
            style={{ marginLeft: 'auto' }}
            onClick={() => setMobileMenuOpen(false)}
            aria-label="Close navigation"
          >
            <X size={15} />
          </button>
        </div>

        <div className="workspace">
          <div className="workspace-icon">{projectName.slice(0, 1).toUpperCase()}</div>
          <div className="workspace-body">
            <select
              aria-label="Project switcher"
              value={projectSlug}
              onChange={(e) => {
                setProjectSlug(e.target.value)
                setSelectedReviewId(null)
                setDeptFilter('')
                setMobileMenuOpen(false)
              }}
            >
              {ownedProjects.length > 0 && (
                <optgroup label="My Games">
                  {ownedProjects.map((p) => (
                    <option key={p.slug} value={p.slug}>
                      {p.name}
                      {p.needs_you_count > 0 ? ` (${p.needs_you_count})` : ''}
                    </option>
                  ))}
                  {ownedProjects.length > 1 && <option value="all">All My Games</option>}
                </optgroup>
              )}
              {sharedProjects.length > 0 && (
                <optgroup label="Friends' Games">
                  {sharedProjects.map((p) => (
                    <option key={p.slug} value={p.slug}>
                      {p.name}{p.owner_display_name ? ` — ${p.owner_display_name}` : ''}
                    </option>
                  ))}
                </optgroup>
              )}
              {projects.length === 0 && <option value="">No games yet</option>}
            </select>
            <small>
              {activePerm === 'owner'
                ? overview?.project.milestone
                  ? `Milestone ${overview.project.milestone}`
                  : 'Game Owner'
                : auth.kind === 'share'
                  ? `Shared link (${auth.share?.permission || 'viewer'})`
                  : `${activeProject?.owner_display_name ? `${activeProject.owner_display_name}'s game · ` : ''}${formatRoleLabel(activePerm)}`}
            </small>
            {isActiveProjectOwner && activeStorageQuotaMb > 0 && (
              <div style={{ marginTop: 5 }} title={`Storage used: ${formatBytes(activeStorageUsed)} of ${activeStorageQuotaMb} MB limit`}>
                <div className="progress-track" style={{ height: 4 }}>
                  <div
                    className="progress-fill"
                    style={{
                      width: `${storagePct}%`,
                      background: storagePct >= 90 ? 'var(--red)' : storagePct >= 75 ? 'var(--amber)' : undefined,
                    }}
                  />
                </div>
                <div className="mono muted" style={{ fontSize: 10, marginTop: 2 }}>
                  {formatBytes(activeStorageUsed)} / {activeStorageQuotaMb} MB
                </div>
              </div>
            )}
          </div>
        </div>

        <div className="sidebar-section">
          <div className="sidebar-label">Workspace</div>
          {(isActiveProjectTeam
            ? ([
                ['needs', 'Needs You', Inbox, needsCount],
                ['reviews', 'All Reviews', Grid2X2, overview?.counts.total_reviews || reviews.length],
                ['board', 'Roadmap & Board', LayoutDashboard, activeProject?.active_claims_count || 0],
                ['tickets', 'Tickets & Ideas', Ticket, tickets.filter((t) => t.status === 'inbox').length],
              ] as const)
            : ([
                ['reviews', 'Shared Reviews', Grid2X2, reviews.length],
                ...(canSubmitTicketOnActiveProject
                  ? ([['tickets', 'My Ideas', Ticket, tickets.length]] as const)
                  : []),
              ] as const)
          ).map(([id, label, Icon, badge]) => (
            <button
              key={id}
              className={`nav-item ${view === id && !selectedReviewId ? 'active' : ''}`}
              onClick={() => navigateView(id)}
            >
              <Icon />
              <span>{label}</span>
              {badge > 0 && (
                <span className={`count mono ${id === 'needs' ? 'alert' : ''}`}>{badge}</span>
              )}
            </button>
          ))}
          {canManageAccess && (
            <button
              className={`nav-item ${view === 'admin' && !selectedReviewId ? 'active' : ''}`}
              onClick={() => navigateView('admin')}
            >
              <Shield />
              <span>{isSiteAdmin ? 'Admin & Sharing' : hasOwnedProjects || (auth?.manageable_projects?.length || 0) > 0 ? 'My Games & Keys' : 'Agent API Keys'}</span>
            </button>
          )}
        </div>

        {(auth.kind === 'owner' || auth.kind === 'friend') && (
          <div className="sidebar-section">
            <div className="sidebar-label">Everyone</div>
            <button
              className={`nav-item ${view === 'community' && !selectedReviewId ? 'active' : ''}`}
              onClick={() => navigateView('community')}
            >
              <Users />
              <span>Community Hub</span>
            </button>
          </div>
        )}

        <div className="sidebar-section departments">
          <div className="sidebar-label">Departments</div>
          {departments.map((d) => (
            <button
              key={d.id}
              className={`nav-item ${view === 'reviews' && !selectedReviewId && deptFilter === d.id ? 'active' : ''}`}
              onClick={() => {
                setDeptFilter(d.id)
                setStatusFilter('all')
                setSelectedReviewId(null)
                setView('reviews')
                setMobileMenuOpen(false)
              }}
            >
              <i
                className={`dept-dot ${
                  d.waiting_reviews > 0 || (d.board?.waiting || 0) > 0
                    ? 'waiting'
                    : d.pow_wow_reviews > 0
                      ? 'pow'
                      : ''
                }`}
              />
              <span>{d.name}</span>
              <span className="count mono">{d.review_count || '—'}</span>
            </button>
          ))}
        </div>

        <div className="sidebar-foot">
          <span
            className={`live-dot ${sseStatus === 'error' ? 'offline' : sseStatus === 'connecting' ? 'connecting' : ''}`}
            title={`SSE stream: ${sseStatus}`}
          />
          <div style={{ minWidth: 0, flex: 1 }}>
            <div style={{ fontSize: 11.5, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {auth.user?.display_name || (auth.kind === 'share' ? 'Guest Link' : 'Review Hub')}
            </div>
            <span className="muted" style={{ fontSize: 10.5 }}>
              {isSiteAdmin
                ? 'Site Admin'
                : auth.kind === 'friend'
                  ? `@${auth.user?.username} · ${canCreateProjects ? 'Creator' : 'Friend'}`
                  : `Guest · ${auth.share?.permission || 'viewer'}`}
            </span>
          </div>
          {auth.user && (auth.kind === 'owner' || auth.kind === 'friend') && (
            <button
              className="btn ghost sm"
              onClick={() => setPasswordOpen(true)}
              title="Change password"
              aria-label="Change password"
            >
              <KeyRound size={13} />
            </button>
          )}
          {auth.user && (auth.kind === 'owner' || auth.kind === 'friend') && (
            <button
              className="btn ghost sm"
              onClick={() => setDevicesOpen(true)}
              title="Signed-in devices"
              aria-label="Signed-in devices"
            >
              <MonitorSmartphone size={13} />
            </button>
          )}
          <button className="btn ghost sm" onClick={handleLogout} title="Sign out">
            <LogOut size={13} />
          </button>
        </div>
      </aside>

      {/* Main Content */}
      <main className="main">
        <header className="topbar">
          <button
            className="btn ghost sm mobile-only"
            onClick={() => setMobileMenuOpen(true)}
            aria-label="Open menu"
          >
            <Menu size={17} />
          </button>

          <div className="crumb">
            {projectName} <span style={{ padding: '0 6px', color: '#555b61' }}>/</span>{' '}
            <strong>
              {selectedReviewId
                ? selectedSummary?.title || selectedReviewId
                : view === 'needs'
                  ? 'Needs You'
                  : view === 'reviews'
                    ? deptFilter
                      ? `Reviews: ${deptName(deptFilter)}`
                      : isActiveProjectTeam
                        ? 'All Reviews'
                        : 'Shared Reviews'
                    : view === 'community'
                      ? 'Community Hub'
                      : view === 'board'
                      ? 'Roadmap & Board'
                      : view === 'admin'
                        ? isSiteAdmin
                          ? 'Admin & Sharing'
                          : 'My Games & Keys'
                        : isActiveProjectTeam
                          ? 'Tickets & Ideas'
                          : 'My Ideas'}
            </strong>
          </div>

          <div className="top-actions">
            {auth.user && (auth.kind === 'owner' || auth.kind === 'friend') && (
              <NotificationBell
                refreshKey={notifRefreshKey}
                onOpen={(n) => {
                  if (n.project_slug && projectSlug !== 'all' && projectSlug !== n.project_slug) setProjectSlug(n.project_slug)
                  if (n.review_id) {
                    openReview(n.review_id)
                  } else {
                    setSelectedReviewId(null)
                    setView('tickets')
                  }
                }}
              />
            )}
            {isActiveProjectOwner && (
              <button
                className="search-trigger"
                onClick={() => setPaletteOpen(true)}
                title="Open Command Palette (⌘K)"
              >
                <Search size={13} />
                <span>Jump or search…</span>
                <kbd>⌘K</kbd>
              </button>
            )}
            {isActiveProjectOwner && waitingReviews.length > 0 && (
              <button className="btn" onClick={() => openReview(waitingReviews[0].id, true)}>
                <Sparkles size={13} color="var(--orange)" /> <span className="btn-label">Start Triage</span>{' '}
                <span className="mono">{waitingReviews.length}</span>
              </button>
            )}
            {canSubmitTicketOnActiveProject && (
              <button className="btn primary" onClick={() => setTicketModalCtx({ open: true })}>
                <Plus size={14} /> <span className="btn-label">{isActiveProjectOwner ? 'Ticket' : 'Suggest Idea'}</span>
              </button>
            )}
          </div>
        </header>

        {connectionErr && (
          <div className="conn-banner">
            <AlertTriangle size={14} />
            <span style={{ flex: 1 }}>{connectionErr}</span>
            <button className="btn sm" onClick={() => refreshAll()}>
              <RefreshCw size={12} /> Retry
            </button>
          </div>
        )}

        {selectedReviewId ? (
          <ReviewDetail
            key={selectedReviewId}
            reviewId={selectedReviewId}
            projectName={projectName}
            deptName={deptName}
            auth={auth}
            refreshKey={detailRefreshKey}
            triage={triage}
            triageRemaining={waitingReviews.length}
            onBack={() => {
              setSelectedReviewId(null)
              setTriage(false)
            }}
            onOpenReview={(id) => openReview(id, false)}
            onTriageNext={handleTriageNext}
            onTriageSkip={handleTriageSkip}
            onMutated={(msg) => refreshAll(msg)}
            onShareToCommunity={(seed) => setComposer({ open: true, seed })}
            onCreateTicket={(opts) =>
              setTicketModalCtx({
                open: true,
                mediaFilename: opts?.mediaFilename,
                detailsPrefix: opts?.detailsPrefix,
              })
            }
          />
        ) : (
          <div className="content">
            {view === 'community' && (
              <CommunityView
                auth={auth}
                refreshKey={communityRefreshKey}
                onCompose={() => setComposer({ open: true })}
                onFlash={(m) => flash(m)}
              />
            )}

            {/* VIEW 1: NEEDS YOU */}
            {view === 'needs' && (
              <>
                <div className="page-title">
                  <div>
                    <div className="eyebrow">{projectName} / INBOX</div>
                    <h1>Needs You</h1>
                    <p className="subtitle">
                      Everything waiting on your direction across all agents—reviews, Pow Wows, and stuck work.
                    </p>
                  </div>
                  {overview?.project.milestone && (
                    <div className="date mono">{projectName.toUpperCase()} · {overview.project.milestone}</div>
                  )}
                </div>

                {waitingReviews.length > 0 ? (
                  <div className="hero">
                    <div className="hero-icon"><Sparkles size={18} /></div>
                    <div>
                      <h2>{waitingReviews.length} review{waitingReviews.length === 1 ? '' : 's'} waiting for your input</h2>
                      <p>Step through them back-to-back in Triage Mode using J/K, 1–5, P (Pow Wow), S (Skip), and ⌘↵.</p>
                    </div>
                    <button className="btn primary" onClick={() => openReview(waitingReviews[0].id, true)}>
                      Review Next ({waitingReviews.length}) <ArrowRight size={13} />
                    </button>
                  </div>
                ) : (
                  <div className="hero calm">
                    <div className="hero-icon"><Check size={18} /></div>
                    <div>
                      <h2>All reviews caught up</h2>
                      <p>
                        {needsCount > 0
                          ? `You still have ${needsCount} item${needsCount === 1 ? '' : 's'} below.`
                          : 'Nothing needs your attention right now.'}
                      </p>
                    </div>
                  </div>
                )}

                {/* Pow Wow Queue */}
                {((overview?.pow_wow_reviews.length || 0) + (overview?.pow_wow_decisions.length || 0)) > 0 && (
                  <>
                    <div className="section-head">
                      <MessageCircle size={15} color="var(--amber)" />
                      <h2>Pow Wow Queue</h2>
                      <span className="subcount mono">
                        {(overview?.pow_wow_reviews.length || 0) + (overview?.pow_wow_decisions.length || 0)}
                      </span>
                    </div>
                    <div className="queue">
                      {overview?.pow_wow_decisions.map((d) => (
                        <div className="queue-row" key={`pw-d-${d.id}`}>
                          <div className="queue-icon"><MessageCircle size={15} /></div>
                          <div style={{ minWidth: 0, flex: 1 }}>
                            <div className="row-title">{d.title}</div>
                            <div className="row-meta">
                              <span className="pill amber">Pow Wow</span>
                              {d.ref_id && <span className="mono">{d.ref_id}</span>}
                              <span>Talk it through with the producer</span>
                            </div>
                          </div>
                          <div className="row-actions">
                            <button
                              className="btn ghost sm"
                              onClick={async () => {
                                const ok = await copyTextToClipboard(`Pow wow on ${d.ref_id || d.title}: ${d.title}`)
                                flash(ok ? 'Pow Wow prompt copied' : 'Could not copy to clipboard')
                              }}
                              title="Copy prompt for chat"
                            >
                              <ClipboardCopy size={12} /> Copy
                            </button>
                            <button
                              className="btn ghost sm"
                              onClick={async () => {
                                try {
                                  await api.answerDecision(d.id, { answer: 'Resolved in chat', resolve: true })
                                  refreshAll('Marked Pow Wow resolved')
                                } catch (ex) {
                                  flash(errorMessage(ex, 'Could not resolve Pow Wow.'))
                                }
                              }}
                            >
                              Mark resolved
                            </button>
                            {d.review_id && (
                              <button className="btn sm" onClick={() => openReview(d.review_id)}>
                                Open <ArrowRight size={12} />
                              </button>
                            )}
                          </div>
                        </div>
                      ))}
                      {overview?.pow_wow_reviews.map((r) => (
                        <div className="queue-row" key={`pw-r-${r.id}`}>
                          <div className="queue-icon"><MessageCircle size={15} /></div>
                          <div style={{ minWidth: 0, flex: 1 }}>
                            <div className="row-title">{r.title}</div>
                            <div className="row-meta">
                              <span className="pill amber">Pow Wow</span>
                              <span>{deptName(r.dept)}</span>
                              {r.agent && <span>· {r.agent}</span>}
                              <span>· {formatRelativeTime(r.updated_at)}</span>
                              <span>· Talk it through with the producer</span>
                            </div>
                          </div>
                          <div className="row-actions">
                            <button
                              className="btn ghost sm"
                              onClick={() => copyPowWowReviewPrompt(r)}
                              title="Copy Pow Wow prompt for chat"
                            >
                              <ClipboardCopy size={12} /> Copy
                            </button>
                            <button
                              className="btn ghost sm"
                              onClick={async () => {
                                try {
                                  await api.updateReview(r.id, { status: 'approved' })
                                  refreshAll('Marked Pow Wow review resolved')
                                } catch (ex) {
                                  flash(errorMessage(ex, 'Could not resolve review.'))
                                }
                              }}
                            >
                              Mark resolved
                            </button>
                            <button className="btn sm" onClick={() => openReview(r.id)}>
                              Open <ArrowRight size={12} />
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </>
                )}

                {/* Reviews Waiting (full-row clickable!) */}
                {waitingReviews.length > 0 && (
                  <>
                    <div className="section-head">
                      <Inbox size={15} color="var(--red)" />
                      <h2>Reviews Waiting on You</h2>
                      <span className="subcount mono">{waitingReviews.length}</span>
                      <button
                        className="right"
                        onClick={() => {
                          setStatusFilter('needs_review')
                          setDeptFilter('')
                          setView('reviews')
                        }}
                      >
                        View all <ChevronRight size={13} />
                      </button>
                    </div>
                    <div className="review-list">
                      {waitingReviews.map((r) => (
                        <div
                          className="review-row clickable"
                          key={r.id}
                          onClick={() => openReview(r.id)}
                          role="button"
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault()
                              openReview(r.id)
                            }
                          }}
                        >
                          {r.thumb_url ? (
                            <img className="thumb" src={r.thumb_url} alt="" loading="lazy" />
                          ) : (
                            <div className="thumb-placeholder">
                              <MediaPlaceholderIcon r={r} />
                            </div>
                          )}
                          <div className="review-info">
                            <div className="row-title">{r.title}</div>
                            {r.questions[0]?.q && (
                              <div className="row-preview muted">Q1: {r.questions[0].q}</div>
                            )}
                            <div className="row-meta">
                              {r.work_order && <span className="pill mono">{r.work_order}</span>}
                              <span className="pill">{deptName(r.dept)}</span>
                              {r.agent && <span className="pill">{r.agent}</span>}
                              {r.active_claim && (
                                <span className={`pill ${r.active_claim.state === 'in_review' ? 'green' : 'amber'}`}>
                                  <Lock size={10} /> {r.active_claim.claimed_by_name}
                                </span>
                              )}
                              <span>{r.question_count} question{r.question_count === 1 ? '' : 's'}</span>
                              <span>· {r.media_count} file{r.media_count === 1 ? '' : 's'}</span>
                              <span>· {formatRelativeTime(r.created_at)}</span>
                            </div>
                          </div>
                          <div className="row-actions" onClick={(e) => e.stopPropagation()}>
                            {r.media_count > 0 && (
                              <button
                                className="btn sm share-btn"
                                onClick={() => shareReviewToCommunity(r.id)}
                                title="Post this review's pictures and clips to the Community Hub"
                              >
                                <Users size={12} /> Share
                              </button>
                            )}
                            <button className="btn sm" onClick={() => openReview(r.id)}>
                              Open Review <ArrowRight size={12} />
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </>
                )}

                {/* Review / stuck rows from the board (no answer box; reviews already listed above are skipped) */}
                {otherRows.length > 0 && (
                  <>
                    <div className="section-head">
                      <CircleHelp size={15} color="var(--amber)" />
                      <h2>Also Waiting</h2>
                      <span className="subcount mono">{otherRows.length}</span>
                    </div>
                    <div className="queue">
                      {otherRows.map((d) => (
                        <NeedsYouRow key={d.id} item={d} onOpenReview={(rid) => openReview(rid)} />
                      ))}
                    </div>
                  </>
                )}

                {/* Older decision / proposal items stored before everything became a review */}
                {legacyDecisions.length > 0 && (
                  <>
                    <div className="section-head">
                      <CircleHelp size={15} color="var(--amber)" />
                      <h2>Older Questions</h2>
                      <span className="subcount mono">{legacyDecisions.length}</span>
                    </div>
                    <div className="queue">
                      {legacyDecisions.map((d) => (
                        <QuickDecisionCard
                          key={d.id}
                          item={d}
                          onAnswered={(msg) => refreshAll(msg)}
                          onOpenReview={(rid) => openReview(rid)}
                        />
                      ))}
                    </div>
                  </>
                )}

                {/* Department Overview */}
                <div className="section-head">
                  <Columns2 size={15} className="muted" />
                  <h2>Department Overview</h2>
                  <button className="right" onClick={() => setView('board')}>
                    Open Roadmap & Board <ChevronRight size={13} />
                  </button>
                </div>
                <div className="overview" style={{ marginBottom: 24 }}>
                  {departments.map((d) => (
                    <button
                      className="dept-card"
                      key={d.id}
                      onClick={() => {
                        setDeptFilter(d.id)
                        setStatusFilter('all')
                        setView('reviews')
                      }}
                    >
                      <div className="dept-top">
                        <span>{d.name}</span>
                        <ChevronRight size={14} className="muted" />
                      </div>
                      <div className="dept-stats">
                        <span><b className="mono">{d.review_count}</b>Reviews</span>
                        <span>
                          <b className={`mono ${d.waiting_reviews || d.board?.waiting ? 'warn' : ''}`}>
                            {d.waiting_reviews || d.board?.waiting || 0}
                          </b>
                          Waiting
                        </span>
                        {d.board?.open !== undefined && (
                          <span><b className="mono">{d.board.open}</b>Open</span>
                        )}
                        {d.board?.done !== undefined && (
                          <span><b className="mono">{d.board.done}</b>Done</span>
                        )}
                      </div>
                    </button>
                  ))}
                </div>

                {/* Recently Submitted (includes feedback, decisions, redlines & tickets!) */}
                {(overview?.recent_submissions.length || 0) > 0 && (
                  <div>
                    <button className="btn ghost sm" onClick={() => setShowRecent((s) => !s)} style={{ marginBottom: 10 }}>
                      <Clock3 size={13} /> Recently Submitted ({overview?.recent_submissions.length})
                      <ChevronDown size={13} style={{ transform: showRecent ? 'rotate(180deg)' : undefined }} />
                    </button>
                    {showRecent && (
                      <div className="queue">
                        {overview?.recent_submissions.slice(0, 12).map((s) => (
                          <div className="queue-row" key={`${s.kind}-${s.id}`}>
                            <div style={{ minWidth: 0, flex: 1 }}>
                              <div className="row-title">{s.title}</div>
                              <div className="row-meta">
                                <span
                                  className={`pill ${
                                    s.collected_at
                                      ? 'green'
                                      : s.advisory && !s.forwarded_at
                                        ? 'amber'
                                        : 'blue'
                                  }`}
                                >
                                  {s.collected_at
                                    ? `Picked up by ${s.collected_by || 'agent'}`
                                    : s.advisory && !s.forwarded_at
                                      ? `${s.kind === 'ticket' ? 'Friend idea' : 'Friend feedback'} (${s.author_name || 'Guest'})`
                                      : 'Waiting for agent'}
                                </span>
                                <span>{formatStatusLabel(s.decision)}</span>
                                <span>· {formatRelativeTime(s.created_at)}</span>
                              </div>
                            </div>
                            {s.review_id ? (
                              <button className="btn ghost sm" onClick={() => openReview(s.review_id)}>
                                View <ArrowRight size={12} />
                              </button>
                            ) : s.kind === 'ticket' ? (
                              <button className="btn ghost sm" onClick={() => navigateView('tickets')}>
                                Triage <ArrowRight size={12} />
                              </button>
                            ) : null}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </>
            )}

            {/* VIEW 2: ALL REVIEWS */}
            {view === 'reviews' && (
              <>
                <div className="page-title">
                  <div>
                    <div className="eyebrow">{projectName} / LIBRARY</div>
                    <h1>{deptFilter ? `${deptName(deptFilter)} Reviews` : 'All Reviews'}</h1>
                    <p className="subtitle">
                      Filter by status, department, or agent. Group multi-round reviews into threads or switch to dense list view.
                    </p>
                  </div>
                </div>

                <div className="filters">
                  <input
                    placeholder="Filter title, WO, agent, question, note…"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                  {[
                    ['all', 'All'],
                    ['needs_review', 'Needs Review'],
                    ['pow_wow', 'Pow Wow'],
                    ['changes_requested', 'Changes'],
                    ['answered', 'Answered'],
                    ['approved', 'Approved'],
                    ['superseded', 'Superseded'],
                  ].map(([k, lbl]) => (
                    <button
                      key={k}
                      className={`btn sm ${statusFilter === k ? 'selected' : ''}`}
                      onClick={() => setStatusFilter(k)}
                    >
                      {lbl}
                    </button>
                  ))}
                  <select value={deptFilter} onChange={(e) => setDeptFilter(e.target.value)} style={{ height: 32, fontSize: 12 }}>
                    <option value="">All departments</option>
                    {departments.map((d) => (
                      <option key={d.id} value={d.id}>{d.name}</option>
                    ))}
                  </select>
                  {agents.length > 0 && (
                    <select value={agentFilter} onChange={(e) => setAgentFilter(e.target.value)} style={{ height: 32, fontSize: 12 }}>
                      <option value="">All agents</option>
                      {agents.map((a) => (
                        <option key={a} value={a}>{a}</option>
                      ))}
                    </select>
                  )}
                  <select
                    aria-label="Sort reviews"
                    value={sortBy}
                    onChange={(e) => setSortBy(e.target.value as SortId)}
                    style={{ height: 32, fontSize: 12 }}
                  >
                    <option value="newest">Sort: Newest</option>
                    <option value="attention">Sort: Needs attention</option>
                    <option value="updated">Sort: Recently updated</option>
                    <option value="work_order">Sort: Work Order</option>
                    <option value="redlines">Sort: Most redlines</option>
                  </select>
                  {statusFilter === 'all' && (
                    <button
                      className={`btn sm ${hideSuperseded ? 'selected' : ''}`}
                      onClick={() => setHideSuperseded((h) => !h)}
                      title="Hide superseded earlier rounds"
                    >
                      {hideSuperseded ? 'Hiding superseded' : 'Showing superseded'}
                    </button>
                  )}
                  <button
                    className={`btn sm ${groupedByThread ? 'selected' : ''}`}
                    style={{ marginLeft: 'auto' }}
                    onClick={() => setGroupedByThread((g) => !g)}
                  >
                    <Layers size={13} /> {groupedByThread ? 'Threads' : 'Flat'}
                  </button>
                  <div className="seg-group" role="group" aria-label="Layout">
                    <button
                      className={`btn sm ${libraryLayout === 'grid' ? 'selected' : ''}`}
                      onClick={() => setLibraryLayout('grid')}
                      title="Gallery grid"
                    >
                      <Grid2X2 size={13} />
                    </button>
                    <button
                      className={`btn sm ${libraryLayout === 'list' ? 'selected' : ''}`}
                      onClick={() => setLibraryLayout('list')}
                      title="Compact list"
                    >
                      <List size={13} />
                    </button>
                  </div>
                </div>

                <div className="section-head">
                  <h2>{displayCards.length} {groupedByThread ? 'threads / reviews' : 'reviews'}</h2>
                  <span className="subcount mono">({reviews.length} total in project)</span>
                </div>

                {libraryLayout === 'list' ? (
                  <div className="panel" style={{ overflowX: 'auto' }}>
                    <table className="table">
                      <thead>
                        <tr>
                          <th>WO</th>
                          <th>Title</th>
                          <th>Status</th>
                          <th>Dept</th>
                          <th>Agent</th>
                          <th className="num">Media / Qs / RL</th>
                          <th className="num">Created</th>
                        </tr>
                      </thead>
                      <tbody>
                        {displayCards.map(({ lead, rounds }) => (
                          <tr key={lead.id} className="clickable" onClick={() => openReview(lead.id)}>
                            <td className="mono">{lead.work_order || '—'}</td>
                            <td>
                              <strong>{lead.title}</strong>
                              {rounds.length > 1 && (
                                <span className="pill blue" style={{ marginLeft: 7 }}>{rounds.length} rounds</span>
                              )}
                            </td>
                            <td>
                              <span className={`pill ${statusPillClass(lead.status)}`}>{formatStatusLabel(lead.status)}</span>
                            </td>
                            <td className="muted">{deptName(lead.dept)}</td>
                            <td className="muted">{lead.agent || '—'}</td>
                            <td className="num mono muted">
                              {lead.media_count}f · {lead.question_count}q · {lead.redline_count}rl
                            </td>
                            <td className="num muted">{formatRelativeTime(lead.created_at)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="gallery">
                    {displayCards.map(({ lead, rounds }) => (
                      <div className="gallery-card" key={lead.id} onClick={() => openReview(lead.id)}>
                        <div className="gallery-thumb">
                          {lead.thumb_url ? (
                            lead.thumb_kind === 'video' && !lead.thumb_url.includes('/thumb') ? (
                              <video src={lead.thumb_url} muted preload="metadata" />
                            ) : (
                              <img src={lead.thumb_url} alt="" loading="lazy" />
                            )
                          ) : (
                            <div className="empty-thumb">
                              <MediaPlaceholderIcon r={lead} />
                            </div>
                          )}
                        </div>
                        <div className="gallery-copy">
                          <div className="row-meta">
                            {lead.work_order && <span className="pill mono">{lead.work_order}</span>}
                            <span className={`pill ${statusPillClass(lead.status)}`}>{formatStatusLabel(lead.status)}</span>
                            <span className="pill">{deptName(lead.dept)}</span>
                            {lead.active_claim && (
                              <span className={`pill ${lead.active_claim.state === 'in_review' ? 'green' : 'amber'}`}>
                                <Lock size={10} /> {lead.active_claim.claimed_by_name}
                              </span>
                            )}
                            {rounds.length > 1 && <span className="pill blue">{rounds.length} rounds</span>}
                          </div>
                          <h3>{lead.title}</h3>
                          {lead.note && <div className="gallery-note">{lead.note}</div>}
                          <div className="row-meta">
                            {lead.agent && <span>{lead.agent} ·</span>}
                            <span>{lead.media_count} file{lead.media_count === 1 ? '' : 's'}</span>
                            {lead.question_count > 0 && <span>· {lead.question_count} Qs</span>}
                            {lead.redline_count > 0 && <span>· {lead.redline_count} redlines</span>}
                            <span style={{ marginLeft: 'auto' }}>{formatRelativeTime(lead.created_at)}</span>
                          </div>
                          {rounds.length > 1 && (
                            <div className="thread-rounds-strip" onClick={(e) => e.stopPropagation()}>
                              {rounds.slice(0, 5).map((rd, idx) => (
                                <button
                                  key={rd.id}
                                  className={`btn ghost sm mono ${idx === 0 ? 'primary' : ''}`}
                                  onClick={() => openReview(rd.id)}
                                  title={rd.title}
                                >
                                  {rd.round_label || `v${rounds.length - idx}`}
                                </button>
                              ))}
                              {rounds.length > 5 && <span className="muted" style={{ fontSize: 11 }}>+{rounds.length - 5}</span>}
                            </div>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {displayCards.length === 0 && (
                  <div className="panel" style={{ padding: 36, textAlign: 'center', marginTop: 14 }}>
                    <AlertTriangle size={20} className="muted" style={{ marginBottom: 8 }} />
                    <div>No reviews match your current filters.</div>
                  </div>
                )}
              </>
            )}

            {/* VIEW 3: ROADMAP & BOARD */}
            {view === 'board' && projectSlug && (
              <BoardView
                projectSlug={projectSlug}
                refreshKey={boardRefreshKey}
                onOpenDept={(depId) => {
                  setDeptFilter(depId)
                  setStatusFilter('all')
                  setView('reviews')
                }}
                onOpenReview={(rid) => openReview(rid)}
                onNewTicket={() => setTicketModalCtx({ open: true })}
              />
            )}

            {/* VIEW 4: TICKETS & FRIEND IDEAS (with attribution, Send-to-Agent forwarding, filters & delete!) */}
            {view === 'tickets' && (
              <>
                <div className="page-title">
                  <div>
                    <div className="eyebrow">{projectName} / {isActiveProjectOwner ? 'TRIAGE & TICKETS' : 'MY IDEAS'}</div>
                    <h1>{isActiveProjectOwner ? 'Tickets & Friend Ideas' : 'My Submitted Ideas'}</h1>
                    <p className="subtitle">
                      {isActiveProjectOwner
                        ? 'Bugs, ideas, art notes, and friend suggestions. Friend ideas stay clearly labeled until you click Send to Agent.'
                        : 'Ideas and bug reports you submitted to this game. The game owner can forward them to their AI agents.'}
                    </p>
                  </div>
                  {canSubmitTicketOnActiveProject && (
                    <button className="btn primary" onClick={() => setTicketModalCtx({ open: true })}>
                      <Plus size={14} /> {isActiveProjectOwner ? 'New Ticket' : 'Suggest Idea'}
                    </button>
                  )}
                </div>

                {tickets.length > 0 && (
                  <div className="filters">
                    <input
                      placeholder="Filter tickets or author…"
                      value={ticketSearch}
                      onChange={(e) => setTicketSearch(e.target.value)}
                    />
                    {['all', 'inbox', 'collected', 'filed'].map((st) => (
                      <button
                        key={st}
                        className={`btn sm ${ticketStatusFilter === st ? 'selected' : ''}`}
                        onClick={() => setTicketStatusFilter(st)}
                      >
                        {st === 'all' ? 'All statuses' : st}
                      </button>
                    ))}
                    <select
                      aria-label="Filter tickets by priority"
                      value={ticketPriorityFilter}
                      onChange={(e) => setTicketPriorityFilter(e.target.value)}
                      style={{ height: 32, fontSize: 12 }}
                    >
                      <option value="all">All priorities</option>
                      <option value="now">now</option>
                      <option value="soon">soon</option>
                      <option value="later">later</option>
                    </select>
                    <select
                      aria-label="Filter tickets by area"
                      value={ticketAreaFilter}
                      onChange={(e) => setTicketAreaFilter(e.target.value)}
                      style={{ height: 32, fontSize: 12 }}
                    >
                      <option value="">All areas</option>
                      {departments.map((d) => (
                        <option key={d.id} value={d.id}>{d.name}</option>
                      ))}
                      <option value="unsure">unsure</option>
                      <option value="kit">kit</option>
                    </select>
                  </div>
                )}

                <div className="panel" style={{ overflowX: 'auto' }}>
                  {filteredTickets.length === 0 ? (
                    <div style={{ padding: 40, textAlign: 'center' }}>
                      <ClipboardList size={24} className="muted" style={{ marginBottom: 8 }} />
                      <div style={{ fontWeight: 600 }}>
                        {tickets.length === 0 ? (isActiveProjectOwner ? 'No tickets yet' : 'No ideas submitted yet') : 'No tickets match your filters'}
                      </div>
                      <p className="subtitle" style={{ marginTop: 4 }}>
                        {isActiveProjectOwner
                          ? 'Click + Ticket from anywhere to send work to the studio, or let friends suggest ideas.'
                          : 'Click + Suggest Idea to drop an idea or bug report into this game’s triage queue.'}
                      </p>
                    </div>
                  ) : (
                    <table className="table">
                      <thead>
                        <tr>
                          <th>Ticket</th>
                          <th>Title &amp; Details</th>
                          <th>From</th>
                          <th>Type</th>
                          <th>Area</th>
                          <th>Priority</th>
                          {isActiveProjectOwner && <th>Milestone</th>}
                          <th>Status / Agent</th>
                          <th>Filed As</th>
                          <th></th>
                        </tr>
                      </thead>
                      <tbody>
                        {filteredTickets.map((t) => {
                          const isPendingFriendIdea = Boolean(t.advisory && !t.forwarded_at)
                          const canDelete =
                            isActiveProjectOwner ||
                            (Boolean(t.advisory) && !t.forwarded_at && !t.collected_at && t.author_user_id === auth.user?.id)
                          return (
                            <tr key={t.id}>
                              <td className="mono">{t.id}</td>
                              <td>
                                <strong>{t.title}</strong>
                                {t.details && (
                                  <div className="muted" style={{ fontSize: 11.5, marginTop: 3, whiteSpace: 'pre-wrap' }}>
                                    {t.details}
                                  </div>
                                )}
                                <div className="row-meta" style={{ marginTop: 5 }}>
                                  {t.review_id && (
                                    <button
                                      className="btn ghost sm"
                                      style={{ paddingLeft: 0 }}
                                      onClick={() => openReview(t.review_id)}
                                    >
                                      Review: {t.review_id} <ArrowRight size={11} />
                                    </button>
                                  )}
                                  {t.media_filename && <span className="pill mono">{t.media_filename}</span>}
                                  {t.attachment_url && (
                                    <button
                                      className="btn ghost sm"
                                      onClick={() => setPreviewTicketShot(t.attachment_url!)}
                                    >
                                      <ImageIcon size={12} /> Screenshot
                                    </button>
                                  )}
                                  <span className="muted">{formatRelativeTime(t.created_at)}</span>
                                </div>
                                <ReplyThread
                                  targetType="ticket"
                                  targetId={t.id}
                                  replies={t.replies ?? []}
                                  canReply={(auth.kind === 'owner' || auth.kind === 'friend') && canCommentPerm(activePerm)}
                                  isOwner={isActiveProjectOwner}
                                  currentUserId={auth.user?.id ?? null}
                                  onChanged={(msg) => refreshAll(msg)}
                                />
                              </td>
                              <td>
                                {t.advisory ? (
                                  <span className="pill amber" title="Submitted by a friend reviewer">
                                    {t.author_name || 'Friend'}
                                  </span>
                                ) : (
                                  <span className="muted" style={{ fontSize: 11.5 }}>
                                    {t.author_name || 'Owner'}
                                  </span>
                                )}
                              </td>
                              <td><span className="pill">{t.type}</span></td>
                              <td>{t.area}</td>
                              <td>
                                {isActiveProjectOwner ? (
                                  <select
                                    aria-label="Ticket priority"
                                    className={`inline-select ${t.priority === 'now' ? 'red' : ''}`}
                                    value={t.priority}
                                    onChange={async (e) => {
                                      try {
                                        await api.updateTicket(t.id, { priority: e.target.value })
                                        refreshAll('Updated ticket priority')
                                      } catch (ex) {
                                        flash(errorMessage(ex, 'Could not update priority.'))
                                      }
                                    }}
                                  >
                                    <option value="now">now</option>
                                    <option value="soon">soon</option>
                                    <option value="later">later</option>
                                  </select>
                                ) : (
                                  <span className={`pill ${t.priority === 'now' ? 'red' : ''}`}>{t.priority}</span>
                                )}
                              </td>
                              {isActiveProjectOwner && <td className="mono">{t.milestone}</td>}
                              <td>
                                {isPendingFriendIdea ? (
                                  <div style={{ display: 'flex', flexDirection: 'column', gap: 4, alignItems: 'flex-start' }}>
                                    <span className="pill amber">Awaiting owner</span>
                                    {isActiveProjectOwner && (
                                      <button
                                        className="btn primary sm"
                                        onClick={async () => {
                                          try {
                                            await api.forwardTicket(t.id)
                                            refreshAll('Friend idea sent to AI agent inbox')
                                          } catch (ex) {
                                            flash(errorMessage(ex, 'Could not forward idea.'))
                                          }
                                        }}
                                        title="Forward this friend's idea to your AI agents (/api/inbox)"
                                      >
                                        <Send size={11} /> Send to Agent
                                      </button>
                                    )}
                                  </div>
                                ) : isActiveProjectOwner ? (
                                  <select
                                    aria-label="Ticket status"
                                    className={`inline-select ${statusPillClass(t.status)}`}
                                    value={t.status}
                                    onChange={async (e) => {
                                      try {
                                        await api.updateTicket(t.id, { status: e.target.value })
                                        refreshAll('Updated ticket status')
                                      } catch (ex) {
                                        flash(errorMessage(ex, 'Could not update status.'))
                                      }
                                    }}
                                  >
                                    <option value="inbox">inbox (agent)</option>
                                    <option value="collected">collected</option>
                                    <option value="filed">filed</option>
                                  </select>
                                ) : (
                                  <span className={`pill ${statusPillClass(t.status)}`}>
                                    {t.status === 'inbox' ? 'sent to agents' : t.status}
                                  </span>
                                )}
                              </td>
                              <td className="mono">{t.filed_as || '—'}</td>
                              <td style={{ textAlign: 'right' }}>
                                {canDelete && (
                                  <button
                                    className="btn ghost sm"
                                    title="Delete ticket"
                                    onClick={async () => {
                                      if (!window.confirm(`Delete ticket ${t.id}?`)) return
                                      try {
                                        await api.deleteTicket(t.id)
                                        refreshAll('Ticket deleted')
                                      } catch (ex) {
                                        flash(errorMessage(ex, 'Could not delete ticket.'))
                                      }
                                    }}
                                  >
                                    <Trash2 size={13} />
                                  </button>
                                )}
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  )}
                </div>
              </>
            )}
            {/* VIEW 5: ADMIN & CREATOR ACCESS / MY GAMES / KEYS */}
            {view === 'admin' && canManageAccess && (
              <AdminView
                auth={auth}
                projects={projects}
                reviews={reviews}
                onFlash={(msg) => flash(msg)}
                onProjectsChanged={async (selectSlug) => {
                  await loadProjects()
                  if (selectSlug) {
                    setProjectSlug(selectSlug)
                    setView('needs')
                  }
                }}
              />
            )}
          </div>
        )}
      </main>

      {isActiveProjectOwner && (
        <CommandPalette
          open={paletteOpen}
          onClose={() => setPaletteOpen(false)}
          reviews={reviews}
          departments={departments}
          tickets={tickets}
          waitingCount={waitingReviews.length}
          onOpenReview={(id) => openReview(id, false)}
          onOpenDept={(depId) => {
            setDeptFilter(depId)
            setStatusFilter('all')
            setSelectedReviewId(null)
            setView('reviews')
          }}
          onNavigate={navigateView}
          onStartTriage={() => waitingReviews[0] && openReview(waitingReviews[0].id, true)}
          onNewTicket={() => setTicketModalCtx({ open: true })}
        />
      )}

      <CommunityComposer
        open={composer.open}
        seed={composer.seed}
        myGames={ownedProjects.map((p) => p.name)}
        onClose={() => setComposer({ open: false })}
        onPosted={(post) => {
          setComposer({ open: false })
          setCommunityRefreshKey((n) => n + 1)
          // Stay where you were (mid-review or in the viewer); the notice links to the hub
          flash(`Shared “${post.title}” to the Community Hub`, 'View →', () => {
            setSelectedReviewId(null)
            setView('community')
          })
        }}
      />

      <DevicesModal
        open={devicesOpen}
        onClose={() => setDevicesOpen(false)}
        onSignedOutHere={() => {
          setDevicesOpen(false)
          handleLogout()
        }}
      />

      <PasswordModal
        open={passwordOpen || (Boolean(auth.user?.must_change_password) && !passwordLater)}
        required={Boolean(auth.user?.must_change_password)}
        username={auth.user?.username || ''}
        onClose={() => {
          setPasswordOpen(false)
          if (auth.user?.must_change_password) {
            // Re-read the account: if the password was changed the flag is gone; if "Later", ask again next visit.
            setPasswordLater(true)
            api.getMe().then(setAuth).catch(() => {})
          }
        }}
      />

      {canSubmitTicketOnActiveProject && (
        <TicketModal
          open={ticketModalCtx.open}
          projectSlug={projectSlug}
          projectName={projectName}
          projects={projects}
          departments={deptDefs}
          milestones={projectMilestones}
          defaultArea={selectedSummary?.dept || deptFilter || 'unsure'}
          linkedReviewId={selectedReviewId || ''}
          linkedReviewTitle={selectedSummary?.title || ''}
          linkedMediaFilename={ticketModalCtx.mediaFilename}
          initialDetailsPrefix={ticketModalCtx.detailsPrefix}
          isGuestShare={auth.kind === 'share'}
          onClose={() => setTicketModalCtx({ open: false })}
          onCreated={(isAdv) => refreshAll(isAdv ? 'Idea sent to game owner triage queue' : 'Ticket added to inbox')}
        />
      )}

      {previewTicketShot && (
        <div className="modal-backdrop" onClick={() => setPreviewTicketShot(null)}>
          <div className="studio" style={{ height: 'auto', maxHeight: '90vh' }} onClick={(e) => e.stopPropagation()}>
            <div className="studio-bar">
              <strong>Ticket Screenshot</strong>
              <button className="btn ghost sm" style={{ marginLeft: 'auto' }} onClick={() => setPreviewTicketShot(null)}>
                <X size={15} />
              </button>
            </div>
            <div style={{ padding: 14, textAlign: 'center', background: '#141517', overflow: 'auto' }}>
              <img src={previewTicketShot} alt="Ticket attachment" style={{ maxWidth: '100%', maxHeight: '76vh' }} />
            </div>
          </div>
        </div>
      )}

      {notice && (
        <div className="notice">
          <Check size={14} />
          <span>{notice.msg}</span>
          {notice.actionLabel && notice.onAction && (
            <button
              className="btn sm primary"
              style={{ marginLeft: 6 }}
              onClick={() => {
                notice.onAction?.()
                setNotice(null)
              }}
            >
              {notice.actionLabel}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

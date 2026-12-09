import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Check,
  ChevronDown,
  ChevronRight,
  CircleHelp,
  ClipboardList,
  Clock3,
  Columns2,
  Film,
  Grid2X2,
  Image as ImageIcon,
  Inbox,
  Layers,
  LayoutDashboard,
  MessageCircle,
  Plus,
  Search,
  Sparkles,
  Ticket,
} from 'lucide-react'
import type {
  DecisionItem,
  ProjectOverviewPayload,
  ProjectSummary,
  ReviewSummary,
  TicketItem,
} from './types'
import { api, formatRelativeTime, formatStatusLabel, statusPillClass } from './api'
import { ReviewDetail } from './components/ReviewDetail'
import { BoardView } from './components/BoardView'
import { TicketModal } from './components/TicketModal'

type ViewId = 'needs' | 'reviews' | 'board' | 'tickets'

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

  const submit = async () => {
    const ans = powWow
      ? 'POW WOW'
      : choice === '__other'
        ? other.trim()
        : choice
    if (!powWow && !ans) return
    setSaving(true)
    try {
      await api.answerDecision(item.id, { answer: ans, comment: comment.trim(), pow_wow: powWow })
      onAnswered(powWow ? 'Moved to Pow Wow queue' : 'Decision saved')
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
        />
        <label className="option" style={{ color: '#e8be63', fontWeight: 600 }}>
          <input type="checkbox" checked={powWow} onChange={(e) => setPowWow(e.target.checked)} />
          Pow Wow
        </label>
        <button className="btn primary sm" disabled={saving || (!powWow && !choice && !other.trim())} onClick={submit}>
          {saving ? 'Saving…' : 'Save'} <ArrowRight size={12} />
        </button>
      </div>
    </div>
  )
}

export default function App() {
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [projectSlug, setProjectSlug] = useState<string>(() => {
    const p = new URLSearchParams(window.location.search).get('project')
    return p || ''
  })
  const [view, setView] = useState<ViewId>(() => {
    const v = new URLSearchParams(window.location.search).get('view')
    if (v === 'reviews' || v === 'board' || v === 'tickets' || v === 'needs') return v
    return 'needs'
  })
  const [selectedReviewId, setSelectedReviewId] = useState<string | null>(() =>
    new URLSearchParams(window.location.search).get('review'),
  )
  const [triage, setTriage] = useState(false)

  const [overview, setOverview] = useState<ProjectOverviewPayload | null>(null)
  const [reviews, setReviews] = useState<ReviewSummary[]>([])
  const [tickets, setTickets] = useState<TicketItem[]>([])

  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [deptFilter, setDeptFilter] = useState(() => new URLSearchParams(window.location.search).get('dept') || '')
  const [agentFilter, setAgentFilter] = useState('')
  const [groupedByThread, setGroupedByThread] = useState(true)
  const [showRecent, setShowRecent] = useState(true)
  const [boardRefreshKey, setBoardRefreshKey] = useState(0)

  const [ticketOpen, setTicketOpen] = useState(false)
  const [notice, setNotice] = useState('')

  const flash = useCallback((msg: string) => {
    setNotice(msg)
    window.setTimeout(() => setNotice((cur) => (cur === msg ? '' : cur)), 3200)
  }, [])

  // Sync URL query params
  useEffect(() => {
    const qs = new URLSearchParams()
    if (projectSlug) qs.set('project', projectSlug)
    if (selectedReviewId) {
      qs.set('review', selectedReviewId)
    } else {
      if (view !== 'needs') qs.set('view', view)
      if (view === 'reviews' && deptFilter) qs.set('dept', deptFilter)
    }
    const nextUrl = qs.toString() ? `/?${qs.toString()}` : '/'
    window.history.replaceState(null, '', nextUrl)
  }, [projectSlug, selectedReviewId, view, deptFilter])

  const loadProjects = useCallback(async () => {
    const res = await api.getProjects()
    setProjects(res.projects)
    setProjectSlug((cur) => cur || res.projects[0]?.slug || 'all')
  }, [])

  const loadWorkspace = useCallback(async (slug: string) => {
    if (!slug) return
    const [ov, rv, tk] = await Promise.all([
      api.getOverview(slug).catch(() => null),
      api.getReviews({ project: slug }),
      api.getTickets(slug),
    ])
    if (ov) setOverview(ov)
    setReviews(rv.reviews)
    setTickets(tk.tickets)
  }, [])

  useEffect(() => {
    loadProjects()
  }, [loadProjects])

  useEffect(() => {
    if (projectSlug) loadWorkspace(projectSlug)
  }, [projectSlug, loadWorkspace])

  // Live SSE refresh when agents upload reviews or pick up feedback
  useEffect(() => {
    const es = new EventSource('/api/events')
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data)
        if (msg.type && msg.type !== 'connected') {
          loadProjects()
          if (projectSlug) loadWorkspace(projectSlug)
          setBoardRefreshKey((n) => n + 1)
        }
      } catch {
        // ignore keepalives
      }
    }
    return () => es.close()
  }, [projectSlug, loadProjects, loadWorkspace])

  // Global Cmd+K search shortcut
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        document.getElementById('global-search')?.focus()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const activeProject = projects.find((p) => p.slug === projectSlug)
  const projectName = projectSlug === 'all' ? 'All Projects' : activeProject?.name || overview?.project.name || projectSlug || 'Review Hub'
  const departments = overview?.departments || []
  const deptDefs = useMemo(
    () => departments.map((d) => ({ id: d.id, name: d.name, agents: d.agents })),
    [departments],
  )
  const deptName = (id: string) => departments.find((d) => d.id === id)?.name || id

  const waitingReviews = overview?.reviews_waiting || []
  const needsCount = overview?.counts.needs_you || 0

  const openReview = (id: string, fromTriage = false) => {
    setSelectedReviewId(id)
    setTriage(fromTriage)
  }

  const refreshAll = useCallback(
    async (msg?: string) => {
      if (msg) flash(msg)
      await loadProjects()
      if (projectSlug) await loadWorkspace(projectSlug)
    },
    [flash, loadProjects, loadWorkspace, projectSlug],
  )

  const handleTriageNext = async () => {
    if (!projectSlug) return
    const ov = await api.getOverview(projectSlug)
    setOverview(ov)
    const remaining = ov.reviews_waiting.filter((r) => r.id !== selectedReviewId)
    if (remaining.length > 0) {
      setSelectedReviewId(remaining[0].id)
    } else {
      setSelectedReviewId(null)
      setTriage(false)
      setView('needs')
      flash('Triage queue cleared!')
    }
    loadProjects()
  }

  const agents = useMemo(
    () => Array.from(new Set(reviews.map((r) => r.agent).filter(Boolean))).sort(),
    [reviews],
  )

  const filteredReviews = useMemo(() => {
    const needle = search.trim().toLowerCase()
    return reviews.filter((r) => {
      if (statusFilter !== 'all' && r.status !== statusFilter) return false
      if (deptFilter && r.dept !== deptFilter) return false
      if (agentFilter && r.agent !== agentFilter) return false
      if (needle && !`${r.title} ${r.id} ${r.work_order} ${r.dept} ${r.agent} ${r.note} ${r.thread_key}`.toLowerCase().includes(needle)) {
        return false
      }
      return true
    })
  }, [reviews, statusFilter, deptFilter, agentFilter, search])

  // Real thread grouping: collapses reviews sharing thread_key into one card with round links
  const displayCards = useMemo(() => {
    if (!groupedByThread) {
      return filteredReviews.map((r) => ({ lead: r, rounds: [r] }))
    }
    const byKey = new Map<string, ReviewSummary[]>()
    const order: string[] = []
    for (const r of filteredReviews) {
      const key = r.thread_key ? `thread:${r.project_slug}:${r.thread_key}` : `single:${r.id}`
      if (!byKey.has(key)) {
        byKey.set(key, [])
        order.push(key)
      }
      byKey.get(key)!.push(r)
    }
    return order.map((k) => {
      const list = byKey.get(k)!
      return { lead: list[0], rounds: list }
    })
  }, [filteredReviews, groupedByThread])

  const selectedSummary = reviews.find((r) => r.id === selectedReviewId)

  return (
    <div className="app">
      {/* Sidebar */}
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">R</span>
          <span>review hub</span>
          <small>STUDIO</small>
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
              }}
            >
              {projects.map((p) => (
                <option key={p.slug} value={p.slug}>
                  {p.name}{p.needs_you_count > 0 ? ` (${p.needs_you_count})` : ''}
                </option>
              ))}
              <option value="all">All Projects</option>
            </select>
            <small>
              {overview?.project.milestone ? `Milestone ${overview.project.milestone}` : 'Multi-agent hub'}
            </small>
          </div>
        </div>

        <div className="sidebar-section">
          <div className="sidebar-label">Workspace</div>
          {([
            ['needs', 'Needs You', Inbox, needsCount],
            ['reviews', 'All Reviews', Grid2X2, overview?.counts.total_reviews || reviews.length],
            ['board', 'Roadmap & Board', LayoutDashboard, 0],
            ['tickets', 'Tickets', Ticket, tickets.filter((t) => t.status === 'inbox').length],
          ] as const).map(([id, label, Icon, badge]) => (
            <button
              key={id}
              className={`nav-item ${view === id && !selectedReviewId ? 'active' : ''}`}
              onClick={() => {
                setView(id)
                setSelectedReviewId(null)
                setTriage(false)
                if (id === 'reviews') setDeptFilter('')
              }}
            >
              <Icon />
              <span>{label}</span>
              {badge > 0 && (
                <span className={`count mono ${id === 'needs' ? 'alert' : ''}`}>{badge}</span>
              )}
            </button>
          ))}
        </div>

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
          <span className="live-dot" title="Connected to Review Hub API" />
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 11.5, fontWeight: 600 }}>Guenhyvar Hub</div>
            <span className="muted" style={{ fontSize: 10.5 }}>Live SQLite + API</span>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <main className="main">
        <header className="topbar">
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
                      : 'All Reviews'
                    : view === 'board'
                      ? 'Roadmap & Board'
                      : 'Tickets'}
            </strong>
          </div>

          <div className="top-actions">
            <div className="search-box">
              <Search size={13} />
              <input
                id="global-search"
                placeholder="Search reviews..."
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value)
                  if (e.target.value) {
                    setView('reviews')
                    setSelectedReviewId(null)
                  }
                }}
              />
              <kbd>⌘K</kbd>
            </div>
            {waitingReviews.length > 0 && (
              <button className="btn" onClick={() => openReview(waitingReviews[0].id, true)}>
                <Sparkles size={13} color="var(--orange)" /> Start Triage <span className="mono">{waitingReviews.length}</span>
              </button>
            )}
            <button className="btn primary" onClick={() => setTicketOpen(true)}>
              <Plus size={14} /> Ticket
            </button>
          </div>
        </header>

        {selectedReviewId ? (
          <ReviewDetail
            reviewId={selectedReviewId}
            projectName={projectName}
            triage={triage}
            triageRemaining={waitingReviews.length}
            onBack={() => {
              setSelectedReviewId(null)
              setTriage(false)
            }}
            onOpenReview={(id) => openReview(id, false)}
            onTriageNext={handleTriageNext}
            onMutated={(msg) => refreshAll(msg)}
          />
        ) : (
          <div className="content">
            {/* VIEW 1: NEEDS YOU */}
            {view === 'needs' && (
              <>
                <div className="page-title">
                  <div>
                    <div className="eyebrow">{projectName} / INBOX</div>
                    <h1>Needs You</h1>
                    <p className="subtitle">
                      Everything waiting on your direction across all agents—reviews, quick decisions, and Pow Wows.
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
                      <p>Step through them back-to-back in Triage Mode using 1–4, P (Pow Wow), and ⌘↵.</p>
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
                          ? `You still have ${needsCount} decision or Pow Wow item${needsCount === 1 ? '' : 's'} below.`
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
                              <span>{d.why}</span>
                            </div>
                          </div>
                          <div className="row-actions">
                            <button
                              className="btn ghost sm"
                              onClick={async () => {
                                await api.answerDecision(d.id, { answer: 'Resolved in chat', resolve: true })
                                refreshAll('Marked Pow Wow resolved')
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
                            </div>
                          </div>
                          <div className="row-actions">
                            <button className="btn sm" onClick={() => openReview(r.id)}>
                              Open Review <ArrowRight size={12} />
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </>
                )}

                {/* Reviews Waiting */}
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
                        <div className="review-row" key={r.id}>
                          {r.thumb_url ? (
                            <img className="thumb" src={r.thumb_url} alt="" loading="lazy" />
                          ) : (
                            <div className="thumb-placeholder">
                              {r.thumb_kind === 'video' ? <Film size={18} /> : <ImageIcon size={18} />}
                            </div>
                          )}
                          <div className="review-info">
                            <div className="row-title">{r.title}</div>
                            <div className="row-meta">
                              {r.work_order && <span className="pill mono">{r.work_order}</span>}
                              <span className="pill">{deptName(r.dept)}</span>
                              {r.agent && <span className="pill">{r.agent}</span>}
                              <span>{r.question_count} question{r.question_count === 1 ? '' : 's'}</span>
                              <span>· {r.media_count} file{r.media_count === 1 ? '' : 's'}</span>
                              <span>· {formatRelativeTime(r.created_at)}</span>
                            </div>
                          </div>
                          <div className="row-actions">
                            <button className="btn sm" onClick={() => openReview(r.id)}>
                              Open Review <ArrowRight size={12} />
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </>
                )}

                {/* Quick Decisions / Proposals / Stuck */}
                {(overview?.quick_decisions.length || 0) > 0 && (
                  <>
                    <div className="section-head">
                      <CircleHelp size={15} color="var(--amber)" />
                      <h2>Decisions & Proposals</h2>
                      <span className="subcount mono">{overview?.quick_decisions.length}</span>
                    </div>
                    <div className="queue">
                      {overview?.quick_decisions.map((d) => (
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

                {/* Recently Submitted */}
                {(overview?.recent_submissions.length || 0) > 0 && (
                  <div>
                    <button className="btn ghost sm" onClick={() => setShowRecent((s) => !s)} style={{ marginBottom: 10 }}>
                      <Clock3 size={13} /> Recently Submitted ({overview?.recent_submissions.length})
                      <ChevronDown size={13} style={{ transform: showRecent ? 'rotate(180deg)' : undefined }} />
                    </button>
                    {showRecent && (
                      <div className="queue">
                        {overview?.recent_submissions.slice(0, 10).map((s) => (
                          <div className="queue-row" key={`${s.kind}-${s.id}`}>
                            <div style={{ minWidth: 0, flex: 1 }}>
                              <div className="row-title">{s.title}</div>
                              <div className="row-meta">
                                <span className={`pill ${s.collected_at ? 'green' : 'blue'}`}>
                                  {s.collected_at ? `Picked up by ${s.collected_by || 'agent'}` : 'Waiting for agent'}
                                </span>
                                <span>{formatStatusLabel(s.decision)}</span>
                                <span>· {formatRelativeTime(s.created_at)}</span>
                              </div>
                            </div>
                            {s.review_id && (
                              <button className="btn ghost sm" onClick={() => openReview(s.review_id)}>
                                View <ArrowRight size={12} />
                              </button>
                            )}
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
                      Filter by status, department, or submitting agent. Group multi-round reviews into threads.
                    </p>
                  </div>
                </div>

                <div className="filters">
                  <input
                    placeholder="Filter by title, work order, agent, note..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                  {[
                    ['all', 'All'],
                    ['needs_review', 'Needs Review'],
                    ['pow_wow', 'Pow Wow'],
                    ['changes_requested', 'Changes Requested'],
                    ['answered', 'Answered'],
                    ['approved', 'Approved'],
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
                  <button
                    className={`btn sm ${groupedByThread ? 'selected' : ''}`}
                    style={{ marginLeft: 'auto' }}
                    onClick={() => setGroupedByThread((g) => !g)}
                  >
                    <Layers size={13} /> {groupedByThread ? 'Grouped by thread' : 'Flat chronological'}
                  </button>
                </div>

                <div className="section-head">
                  <h2>{displayCards.length} {groupedByThread ? 'threads / reviews' : 'reviews'}</h2>
                  <span className="subcount mono">({filteredReviews.length} total)</span>
                </div>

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
                          <div className="empty-thumb"><ImageIcon size={24} /></div>
                        )}
                      </div>
                      <div className="gallery-copy">
                        <div className="row-meta">
                          {lead.work_order && <span className="pill mono">{lead.work_order}</span>}
                          <span className={`pill ${statusPillClass(lead.status)}`}>{formatStatusLabel(lead.status)}</span>
                          <span className="pill">{deptName(lead.dept)}</span>
                          {rounds.length > 1 && (
                            <span className="pill blue">{rounds.length} rounds</span>
                          )}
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
                {displayCards.length === 0 && (
                  <div className="panel" style={{ padding: 36, textAlign: 'center' }}>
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
                onNewTicket={() => setTicketOpen(true)}
              />
            )}

            {/* VIEW 4: TICKETS */}
            {view === 'tickets' && (
              <>
                <div className="page-title">
                  <div>
                    <div className="eyebrow">{projectName} / TICKETS</div>
                    <h1>Tickets</h1>
                    <p className="subtitle">
                      Bugs, ideas, art notes, and tasks filed for agents to pick up and triage into the backlog.
                    </p>
                  </div>
                  <button className="btn primary" onClick={() => setTicketOpen(true)}>
                    <Plus size={14} /> New Ticket
                  </button>
                </div>

                <div className="panel" style={{ overflowX: 'auto' }}>
                  {tickets.length === 0 ? (
                    <div style={{ padding: 40, textAlign: 'center' }}>
                      <ClipboardList size={24} className="muted" style={{ marginBottom: 8 }} />
                      <div style={{ fontWeight: 600 }}>No tickets yet</div>
                      <p className="subtitle" style={{ marginTop: 4 }}>
                        Click <strong>+ Ticket</strong> from anywhere to send work to the studio.
                      </p>
                    </div>
                  ) : (
                    <table className="table">
                      <thead>
                        <tr>
                          <th>Ticket</th>
                          <th>Title & Details</th>
                          <th>Type</th>
                          <th>Area</th>
                          <th>Priority</th>
                          <th>Milestone</th>
                          <th>Status</th>
                          <th>Filed As</th>
                        </tr>
                      </thead>
                      <tbody>
                        {tickets.map((t) => (
                          <tr key={t.id}>
                            <td className="mono">{t.id}</td>
                            <td>
                              <strong>{t.title}</strong>
                              {t.details && <div className="muted" style={{ fontSize: 11.5, marginTop: 3 }}>{t.details}</div>}
                              {t.review_id && (
                                <button
                                  className="btn ghost sm"
                                  style={{ marginTop: 4, paddingLeft: 0 }}
                                  onClick={() => openReview(t.review_id)}
                                >
                                  Linked review: {t.review_id} <ArrowRight size={11} />
                                </button>
                              )}
                            </td>
                            <td><span className="pill">{t.type}</span></td>
                            <td>{t.area}</td>
                            <td><span className={`pill ${t.priority === 'now' ? 'red' : ''}`}>{t.priority}</span></td>
                            <td className="mono">{t.milestone}</td>
                            <td>
                              <span className={`pill ${t.status === 'filed' ? 'green' : t.status === 'collected' ? 'blue' : 'amber'}`}>
                                {t.status}
                              </span>
                            </td>
                            <td className="mono">{t.filed_as || '—'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              </>
            )}
          </div>
        )}
      </main>

      <TicketModal
        open={ticketOpen}
        projectSlug={projectSlug || 'mend-river'}
        projectName={projectName}
        departments={deptDefs}
        defaultArea={selectedSummary?.dept || deptFilter || 'unsure'}
        linkedReviewId={selectedReviewId || ''}
        linkedReviewTitle={selectedSummary?.title || ''}
        onClose={() => setTicketOpen(false)}
        onCreated={() => refreshAll('Ticket added to inbox')}
      />

      {notice && (
        <div className="notice">
          <Check size={14} /> {notice}
        </div>
      )}
    </div>
  )
}

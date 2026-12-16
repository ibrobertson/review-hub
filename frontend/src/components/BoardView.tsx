import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, CheckCircle2, ExternalLink, GitBranch, Lock, Plus, Unlock } from 'lucide-react'
import type { BoardPayload, DeptBoardData } from '../types'
import { api, formatLeaseRemaining, formatRelativeTime, normReviewId, statusPillClass } from '../api'
import { errorMessage, safeHttpUrl, sanitizeHtml } from '../utils'

interface BoardViewProps {
  projectSlug: string
  refreshKey?: number
  onOpenDept: (deptId: string) => void
  onOpenReview: (reviewId: string) => void
  onNewTicket: () => void
}

export function BoardView({ projectSlug, refreshKey = 0, onOpenDept, onOpenReview, onNewTicket }: BoardViewProps) {
  const [data, setData] = useState<BoardPayload | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadErr, setLoadErr] = useState('')
  const [woStatusFilter, setWoStatusFilter] = useState('all')
  const [woDeptFilter, setWoDeptFilter] = useState('')
  const [expandAllBacklogs, setExpandAllBacklogs] = useState(false)
  const [claimErr, setClaimErr] = useState('')
  const [busyClaimKey, setBusyClaimKey] = useState('')
  const reqSeqRef = useRef(0)

  const reload = useCallback(() => {
    const seq = ++reqSeqRef.current
    setLoadErr('')
    api
      .getBoard(projectSlug)
      .then((res) => {
        if (seq !== reqSeqRef.current) return
        setData(res)
      })
      .catch((ex) => {
        if (seq !== reqSeqRef.current) return
        setData(null)
        setLoadErr(errorMessage(ex, 'Failed to load studio board.'))
      })
      .finally(() => {
        if (seq === reqSeqRef.current) setLoading(false)
      })
  }, [projectSlug])

  useEffect(() => {
    setData(null)
    setLoading(true)
    reload()
  }, [projectSlug, reload])

  useEffect(() => {
    if (refreshKey > 0) reload()
  }, [refreshKey, reload])

  const depts = data?.board?.depts
  const deptEntries = useMemo(
    () => (depts ? (Object.entries(depts) as Array<[string, DeptBoardData]>) : []),
    [depts],
  )

  const uniqueOrders = useMemo(() => {
    const allOrders = deptEntries.flatMap(([depId, d]) =>
      (d.orders || []).map((o) => ({ ...o, dept: depId })),
    )
    const dedup = Array.from(new Map(allOrders.map((o) => [o.id, o])).values())
    const statusOrder = ['waiting on user', 'queued for agent', 'in review', 'in progress', 'blocked', 'ready', 'proposed']
    dedup.sort((a, b) => {
      const ai = statusOrder.indexOf(a.status)
      const bi = statusOrder.indexOf(b.status)
      return (ai === -1 ? 99 : ai) - (bi === -1 ? 99 : bi) || a.id.localeCompare(b.id)
    })
    return dedup
  }, [deptEntries])

  const filteredOrders = useMemo(
    () =>
      uniqueOrders.filter((o) => {
        if (woStatusFilter !== 'all' && o.status !== woStatusFilter) return false
        if (woDeptFilter && o.dept !== woDeptFilter) return false
        return true
      }),
    [uniqueOrders, woStatusFilter, woDeptFilter],
  )

  const activeClaims = data?.active_claims || []
  const claimByWo = useMemo(() => {
    const m = new Map<string, (typeof activeClaims)[number]>()
    for (const c of activeClaims) {
      if (c.work_order) m.set(c.work_order.toUpperCase(), c)
      if (c.target_type === 'wo') m.set(c.target_id.toUpperCase(), c)
    }
    return m
  }, [activeClaims])

  const quickCheckout = async (targetType: 'wo' | 'ticket', targetId: string, dept = '') => {
    const key = `${targetType}:${targetId}`
    setBusyClaimKey(key)
    setClaimErr('')
    try {
      await api.createClaim({
        project_slug: data?.project_slug || projectSlug,
        target_type: targetType,
        target_id: targetId,
        work_order: targetType === 'wo' ? targetId : '',
        dept,
        branch: targetType === 'wo' ? targetId.toLowerCase() : '',
      })
      reload()
    } catch (ex) {
      setClaimErr(errorMessage(ex))
    } finally {
      setBusyClaimKey('')
    }
  }

  const releaseClaim = async (claimId: number) => {
    setBusyClaimKey(`rel:${claimId}`)
    setClaimErr('')
    try {
      await api.releaseClaim(claimId)
      reload()
    } catch (ex) {
      setClaimErr(errorMessage(ex))
    } finally {
      setBusyClaimKey('')
    }
  }

  const completeClaim = async (claimId: number) => {
    setBusyClaimKey(`done:${claimId}`)
    setClaimErr('')
    try {
      await api.completeClaim(claimId)
      reload()
    } catch (ex) {
      setClaimErr(errorMessage(ex))
    } finally {
      setBusyClaimKey('')
    }
  }

  if (loading && !data) {
    return <p className="muted">Loading studio board…</p>
  }
  if (loadErr) {
    return (
      <div className="panel" style={{ padding: 24 }}>
        <div className="community-error" style={{ marginBottom: 12 }}>{loadErr}</div>
        <button type="button" className="btn" onClick={reload}>Retry</button>
      </div>
    )
  }
  if (!data || !data.board || !data.board.depts) {
    return (
      <>
        {activeClaims.length > 0 && (
          <div className="panel" style={{ padding: 16, marginBottom: 18 }}>
            <div className="eyebrow" style={{ marginBottom: 8 }}>Active Checkouts ({activeClaims.length})</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {activeClaims.map((c) => {
                const prHref = safeHttpUrl(c.pr_url)
                return (
                <div key={c.id} style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 12 }}>
                  <Lock size={12} color="var(--amber)" />
                  <strong className="mono">{c.work_order || `${c.target_type}:${c.target_id}`}</strong>
                  <span>by <strong>{c.claimed_by_name}</strong></span>
                  {c.branch && <span className="pill mono"><GitBranch size={10} /> {c.branch}</span>}
                  {prHref && (
                    <a className="btn sm" href={prHref} target="_blank" rel="noopener noreferrer">
                      <ExternalLink size={10} /> PR
                    </a>
                  )}
                  <span className="muted mono" style={{ fontSize: 11 }}>{c.state === 'in_review' ? 'in review' : formatLeaseRemaining(c.remaining_seconds)}</span>
                </div>
                )
              })}
            </div>
          </div>
        )}
        <div className="panel" style={{ padding: 28 }}>
          <h2 style={{ marginBottom: 8 }}>No Studio Board Published Yet</h2>
          <p className="subtitle">
            Push a board snapshot with <code>send_review.py --game "&lt;Game&gt;" --board</code> (or{' '}
            <code>POST /api/projects/{projectSlug}/board</code>) to display milestones, department backlogs, work orders,
            and the roadmap here.
          </p>
        </div>
      </>
    )
  }

  const deptName = (id: string) => data.departments.find((d) => d.id === id)?.name || id
  const ms = data.board.milestone || 'M1'
  const allMilestones = Array.from(
    new Set(deptEntries.flatMap(([, d]) => Object.keys(d.by_milestone || {}))),
  ).sort((a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' }))

  const totals = deptEntries.reduce(
    (acc, [, d]) => {
      acc.open += d.open || 0
      acc.cur_open += d.cur_open || 0
      acc.in_progress += d.in_progress || 0
      acc.done += d.done || 0
      acc.total += d.total || 0
      return acc
    },
    { open: 0, cur_open: 0, in_progress: 0, waiting: 0, done: 0, total: 0 },
  )
  totals.waiting = uniqueOrders.filter((o) => o.status === 'waiting on user').length
  const pctDone = totals.total > 0 ? Math.round((totals.done / totals.total) * 100) : 0
  const woStatuses = Array.from(new Set(uniqueOrders.map((o) => o.status)))

  return (
    <>
      <div className="page-title">
        <div>
          <div className="eyebrow">{data.project_name} / STUDIO</div>
          <h1>Roadmap & Board</h1>
          <p className="subtitle">
            Milestone progress, department backlogs, active work orders, and filed tickets.
          </p>
        </div>
        {data.board.updated && (
          <div className="date mono">Snapshot {data.board.updated}</div>
        )}
      </div>

      <div className="kpis">
        <div className="kpi">Current Milestone<b className="mono">{ms}</b></div>
        <div className="kpi">Open<b className="mono">{totals.open}</b></div>
        <div className="kpi">{ms} Open<b className="mono">{totals.cur_open}</b></div>
        <div className="kpi">In Progress<b className="mono">{totals.in_progress}</b></div>
        <div className={`kpi ${totals.waiting ? 'warn' : ''}`}>Waiting on You<b className="mono">{totals.waiting}</b></div>
        <div className="kpi">Checked Out<b className="mono">{activeClaims.length}</b></div>
        <div className="kpi">
          Done ({pctDone}%)
          <b className="mono">{totals.done}</b>
          <div className="progress-track" style={{ marginTop: 6 }}>
            <div className="progress-fill" style={{ width: `${pctDone}%` }} />
          </div>
        </div>
      </div>

      {claimErr && (
        <div style={{ marginBottom: 14, padding: '8px 12px', borderRadius: 6, background: '#4a2626', color: '#f6a09a', fontSize: 12 }}>
          {claimErr}
        </div>
      )}

      {activeClaims.length > 0 && (
        <>
          <div className="section-head">
            <h2>Active Checkouts (Live Team Work)</h2>
            <span className="subcount mono">{activeClaims.length} active</span>
          </div>
          <div className="panel" style={{ marginBottom: 26, overflowX: 'auto' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Target</th>
                  <th>Held By</th>
                  <th>Branch / PR</th>
                  <th>Paths</th>
                  <th>Lease</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {activeClaims.map((c) => (
                  <tr key={c.id}>
                    <td>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                        <Lock size={12} color={c.state === 'in_review' ? 'var(--green)' : 'var(--amber)'} />
                        <strong className="mono">{c.work_order || c.target_id}</strong>
                        <span className={`pill ${c.state === 'in_review' ? 'green' : 'amber'}`}>
                          {c.state === 'in_review' ? 'in review' : c.target_type}
                        </span>
                      </div>
                      {c.note && <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>{c.note}</div>}
                    </td>
                    <td>
                      <strong>{c.claimed_by_name}</strong>
                      {c.agent_name && <div className="muted" style={{ fontSize: 11 }}>{c.agent_name}</div>}
                    </td>
                    <td>
                      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                        {c.branch ? <span className="pill mono"><GitBranch size={10} /> {c.branch}</span> : <span className="muted">—</span>}
                        {safeHttpUrl(c.pr_url) && (
                          <a className="btn sm" href={safeHttpUrl(c.pr_url)} target="_blank" rel="noopener noreferrer">
                            <ExternalLink size={10} /> PR
                          </a>
                        )}
                      </div>
                    </td>
                    <td className="mono muted" style={{ fontSize: 11 }}>
                      {c.paths.length > 0 ? c.paths.join(', ') : '—'}
                    </td>
                    <td className="mono muted" style={{ fontSize: 11 }}>
                      {c.state === 'in_review' ? 'awaiting approval' : formatLeaseRemaining(c.remaining_seconds)}
                    </td>
                    <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                      {c.target_type === 'review' && (
                        <button type="button" className="btn ghost sm" style={{ marginRight: 4 }} onClick={() => onOpenReview(c.target_id)}>
                          Open
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn ghost sm"
                        style={{ marginRight: 4 }}
                        disabled={Boolean(busyClaimKey)}
                        onClick={() => completeClaim(c.id)}
                        title="Mark merged/completed"
                      >
                        <CheckCircle2 size={12} />
                      </button>
                      <button
                        type="button"
                        className="btn ghost sm"
                        disabled={Boolean(busyClaimKey)}
                        onClick={() => releaseClaim(c.id)}
                        title="Release checkout"
                      >
                        <Unlock size={12} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      <div className="section-head">
        <h2>Backlog Summary by Department</h2>
        <span className="subcount">Click any row to filter that department's reviews</span>
      </div>
      <div className="panel" style={{ marginBottom: 26, overflowX: 'auto' }}>
        <table className="table">
          <thead>
            <tr>
              <th>Department</th>
              <th>Progress</th>
              <th className="num">Open</th>
              {allMilestones.map((m) => (
                <th key={m} className="num">{m} Open</th>
              ))}
              <th className="num">In Progress</th>
              <th className="num">Waiting</th>
              <th className="num">Done</th>
              <th className="num">Total</th>
            </tr>
          </thead>
          <tbody>
            {deptEntries.map(([depId, d]) => {
              const dpct = d.total && d.total > 0 ? Math.round(((d.done || 0) / d.total) * 100) : 0
              return (
                <tr key={depId} className="clickable" onClick={() => onOpenDept(depId)}>
                  <td><strong>{deptName(depId)}</strong></td>
                  <td style={{ minWidth: 110 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                      <div className="progress-track" style={{ flex: 1 }}>
                        <div className="progress-fill" style={{ width: `${dpct}%` }} />
                      </div>
                      <span className="mono muted" style={{ fontSize: 10.5, width: 32, textAlign: 'right' }}>{dpct}%</span>
                    </div>
                  </td>
                  <td className="num mono">{d.open || 0}</td>
                  {allMilestones.map((m) => (
                    <td key={m} className="num mono">{d.by_milestone?.[m] || '—'}</td>
                  ))}
                  <td className="num mono">{d.in_progress || '—'}</td>
                  <td
                    className="num mono"
                    style={{ color: d.waiting ? 'var(--red)' : undefined, fontWeight: d.waiting ? 700 : undefined }}
                  >
                    {d.waiting || '—'}
                  </td>
                  <td className="num mono">{d.done || 0}</td>
                  <td className="num mono">{d.total || 0}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <div className="section-head">
        <h2>Active Work Orders</h2>
        <span className="subcount mono">{filteredOrders.length} / {uniqueOrders.length}</span>
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          <select
            aria-label="Filter work orders by status"
            value={woStatusFilter}
            onChange={(e) => setWoStatusFilter(e.target.value)}
            style={{ height: 28, fontSize: 11.5, padding: '0 7px' }}
          >
            <option value="all">All statuses</option>
            {woStatuses.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
          <select
            aria-label="Filter work orders by department"
            value={woDeptFilter}
            onChange={(e) => setWoDeptFilter(e.target.value)}
            style={{ height: 28, fontSize: 11.5, padding: '0 7px' }}
          >
            <option value="">All departments</option>
            {deptEntries.map(([depId]) => (
              <option key={depId} value={depId}>{deptName(depId)}</option>
            ))}
          </select>
        </div>
      </div>
      <div className="panel" style={{ marginBottom: 26, overflowX: 'auto' }}>
        {filteredOrders.length === 0 ? (
          <div style={{ padding: 20 }} className="muted">No work orders match the current filter.</div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>WO</th>
                <th>Title</th>
                <th>Status</th>
                <th>Checked Out</th>
                <th>Owner</th>
                <th>Dept</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {filteredOrders.map((o) => {
                const normalizedReview = normReviewId(o.review)
                const claim = claimByWo.get(o.id.toUpperCase())
                return (
                  <tr key={o.id}>
                    <td className="mono"><strong>{o.id}</strong></td>
                    <td>{o.title}</td>
                    <td>
                      <span
                        className={`pill ${
                          o.status === 'waiting on user'
                            ? 'red'
                            : o.status === 'queued for agent'
                              ? 'green'
                              : o.status === 'in progress' || o.status === 'in review'
                                ? 'blue'
                                : ''
                        }`}
                      >
                        {o.status}
                      </span>
                    </td>
                    <td>
                      {claim ? (
                        <span className={`pill ${claim.state === 'in_review' ? 'green' : 'amber'}`}>
                          <Lock size={10} /> {claim.claimed_by_name}
                        </span>
                      ) : (
                        <button
                          className="btn ghost sm"
                          disabled={busyClaimKey === `wo:${o.id}`}
                          onClick={() => quickCheckout('wo', o.id, o.dept)}
                        >
                          <Lock size={11} /> Check Out
                        </button>
                      )}
                    </td>
                    <td className="muted">{o.owner || '—'}</td>
                    <td className="muted">{deptName(o.dept)}</td>
                    <td style={{ textAlign: 'right' }}>
                      {normalizedReview && (
                        <button className="btn ghost sm" onClick={() => onOpenReview(normalizedReview)}>
                          Review <ArrowRight size={12} />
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

      <div className="section-head">
        <h2>Department Backlogs</h2>
        <span className="subcount">Expand to inspect individual items</span>
        <button className="right" onClick={() => setExpandAllBacklogs((e) => !e)}>
          {expandAllBacklogs ? 'Collapse all' : 'Expand all'}
        </button>
      </div>
      <div className="panel" style={{ marginBottom: 26 }}>
        {deptEntries.map(([depId, d]) =>
          d.backlog_html ? (
            <details className="backlog-details" key={`${depId}-${expandAllBacklogs}`} open={expandAllBacklogs}>
              <summary>
                {deptName(depId)}{' '}
                <span className="muted mono" style={{ fontWeight: 400, marginLeft: 8 }}>
                  {d.open} open / {d.total} total
                </span>
              </summary>
              <div className="md-body" style={{ marginTop: 8, overflowX: 'auto' }} dangerouslySetInnerHTML={{ __html: sanitizeHtml(d.backlog_html) }} />
            </details>
          ) : null,
        )}
      </div>

      <div className="section-head">
        <h2>Your Tickets</h2>
        <span className="subcount mono">{data.tickets.length}</span>
        <button className="right" onClick={onNewTicket}>
          <Plus size={13} /> New Ticket
        </button>
      </div>
      <div className="panel" style={{ marginBottom: 26, overflowX: 'auto' }}>
        {data.tickets.length === 0 ? (
          <div style={{ padding: 20 }} className="muted">No tickets filed yet.</div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Ticket</th>
                <th>Title</th>
                <th>Area</th>
                <th>Priority</th>
                <th>Status</th>
                <th>Filed As</th>
              </tr>
            </thead>
            <tbody>
              {data.tickets.map((t) => (
                <tr key={t.id}>
                  <td className="mono">{t.id}</td>
                  <td>
                    {t.title}
                    <div className="row-meta" style={{ marginTop: 3 }}>
                      {t.advisory && t.author_name && (
                        <span className="pill amber">From {t.author_name}</span>
                      )}
                      <span className="muted" style={{ fontSize: 11 }}>{formatRelativeTime(t.created_at)}</span>
                    </div>
                  </td>
                  <td>{t.area}</td>
                  <td><span className={`pill ${t.priority === 'now' ? 'red' : ''}`}>{t.priority}</span></td>
                  <td>
                    <span className={`pill ${t.advisory && !t.forwarded_at ? 'amber' : statusPillClass(t.status)}`}>
                      {t.advisory && !t.forwarded_at ? 'friend idea' : t.status}
                    </span>
                    {t.active_claim ? (
                      <span className="pill blue" style={{ marginLeft: 5 }}>
                        <Lock size={10} /> {t.active_claim.claimed_by_name}
                      </span>
                    ) : (
                      t.status === 'inbox' && (
                        <button
                          className="btn ghost sm"
                          style={{ marginLeft: 5 }}
                          disabled={busyClaimKey === `ticket:${t.id}`}
                          onClick={() => quickCheckout('ticket', t.id, t.area)}
                        >
                          <Lock size={10} /> Check Out
                        </button>
                      )
                    )}
                  </td>
                  <td className="mono">{t.filed_as || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {data.roadmap_html && (
        <>
          <div className="section-head">
            <h2>The Plan (ROADMAP.md)</h2>
          </div>
          <div className="panel" style={{ padding: '16px 20px' }}>
            <div className="md-body" dangerouslySetInnerHTML={{ __html: sanitizeHtml(data.roadmap_html) }} />
          </div>
        </>
      )}
    </>
  )
}

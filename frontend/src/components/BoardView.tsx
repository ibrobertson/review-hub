import { useEffect, useMemo, useState } from 'react'
import { ArrowRight, ExternalLink, Plus } from 'lucide-react'
import type { BoardPayload, DeptBoardData } from '../types'
import { api, formatRelativeTime, normReviewId, statusPillClass } from '../api'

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
  const [woStatusFilter, setWoStatusFilter] = useState('all')
  const [woDeptFilter, setWoDeptFilter] = useState('')
  const [expandAllBacklogs, setExpandAllBacklogs] = useState(false)

  useEffect(() => {
    if (!data) setLoading(true)
    api
      .getBoard(projectSlug)
      .then(setData)
      .catch(() => setData(null))
      .finally(() => setLoading(false))
  }, [projectSlug, refreshKey]) // eslint-disable-line react-hooks/exhaustive-deps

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

  if (loading && !data) {
    return <p className="muted">Loading studio board…</p>
  }
  if (!data || !data.board || !data.board.depts) {
    return (
      <div className="panel" style={{ padding: 28 }}>
        <h2 style={{ marginBottom: 8 }}>No Studio Board Published Yet</h2>
        <p className="subtitle">
          Push a board snapshot with <code>send_review.py --game "&lt;Game&gt;" --board</code> (or{' '}
          <code>POST /api/projects/{projectSlug}/board</code>) to display milestones, department backlogs, work orders,
          and the roadmap here.
        </p>
      </div>
    )
  }

  const deptName = (id: string) => data.departments.find((d) => d.id === id)?.name || id
  const ms = data.board.milestone || 'M1'
  const allMilestones = Array.from(
    new Set(deptEntries.flatMap(([, d]) => Object.keys(d.by_milestone || {}))),
  ).sort()

  const totals = deptEntries.reduce(
    (acc, [, d]) => {
      acc.open += d.open || 0
      acc.cur_open += d.cur_open || 0
      acc.in_progress += d.in_progress || 0
      acc.waiting += d.waiting || 0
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
        <div className="kpi">
          Done ({pctDone}%)
          <b className="mono">{totals.done}</b>
          <div className="progress-track" style={{ marginTop: 6 }}>
            <div className="progress-fill" style={{ width: `${pctDone}%` }} />
          </div>
        </div>
      </div>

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
                <th>Owner</th>
                <th>Dept</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {filteredOrders.map((o) => {
                const normalizedReview = normReviewId(o.review)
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
              <div className="md-body" style={{ marginTop: 8, overflowX: 'auto' }} dangerouslySetInnerHTML={{ __html: d.backlog_html }} />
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
            <ExternalLink size={13} className="muted" />
          </div>
          <div className="panel" style={{ padding: '16px 20px' }}>
            <div className="md-body" dangerouslySetInnerHTML={{ __html: data.roadmap_html }} />
          </div>
        </>
      )}
    </>
  )
}

import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowRight,
  Columns2,
  Grid2X2,
  Inbox,
  LayoutDashboard,
  Plus,
  Search,
  Sparkles,
  Ticket,
} from 'lucide-react'
import type { DeptOverviewCard, ReviewSummary, TicketItem } from '../types'
import { formatStatusLabel, statusPillClass } from '../api'

interface CommandItem {
  id: string
  group: 'Action' | 'Review' | 'Department' | 'Ticket'
  title: string
  subtitle?: string
  badge?: string
  badgeClass?: string
  onSelect: () => void
}

interface CommandPaletteProps {
  open: boolean
  onClose: () => void
  reviews: ReviewSummary[]
  departments: DeptOverviewCard[]
  tickets: TicketItem[]
  waitingCount: number
  onOpenReview: (id: string) => void
  onOpenDept: (deptId: string) => void
  onNavigate: (view: 'needs' | 'reviews' | 'board' | 'tickets') => void
  onStartTriage: () => void
  onNewTicket: () => void
}

export function CommandPalette({
  open,
  onClose,
  reviews,
  departments,
  tickets,
  waitingCount,
  onOpenReview,
  onOpenDept,
  onNavigate,
  onStartTriage,
  onNewTicket,
}: CommandPaletteProps) {
  const [query, setQuery] = useState('')
  const [selectedIdx, setSelectedIdx] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([])

  useEffect(() => {
    if (!open) return
    setQuery('')
    setSelectedIdx(0)
    const timer = window.setTimeout(() => inputRef.current?.focus(), 10)
    return () => window.clearTimeout(timer)
  }, [open])

  const items = useMemo<CommandItem[]>(() => {
    const q = query.trim().toLowerCase()
    const out: CommandItem[] = []

    const actions: CommandItem[] = [
      ...(waitingCount > 0
        ? [
            {
              id: 'act-triage',
              group: 'Action' as const,
              title: `Start Triage Queue (${waitingCount} waiting)`,
              subtitle: 'Step through waiting reviews with keyboard shortcuts',
              onSelect: () => {
                onClose()
                onStartTriage()
              },
            },
          ]
        : []),
      {
        id: 'act-ticket',
        group: 'Action',
        title: 'New Ticket',
        subtitle: 'File a bug, idea, art note, or task',
        onSelect: () => {
          onClose()
          onNewTicket()
        },
      },
      {
        id: 'act-needs',
        group: 'Action',
        title: 'Go to Needs You',
        onSelect: () => {
          onClose()
          onNavigate('needs')
        },
      },
      {
        id: 'act-reviews',
        group: 'Action',
        title: 'Go to All Reviews',
        onSelect: () => {
          onClose()
          onNavigate('reviews')
        },
      },
      {
        id: 'act-board',
        group: 'Action',
        title: 'Go to Roadmap & Board',
        onSelect: () => {
          onClose()
          onNavigate('board')
        },
      },
      {
        id: 'act-tickets',
        group: 'Action',
        title: 'Go to Tickets',
        onSelect: () => {
          onClose()
          onNavigate('tickets')
        },
      },
    ]

    for (const a of actions) {
      if (!q || `${a.title} ${a.subtitle || ''}`.toLowerCase().includes(q)) out.push(a)
    }

    // Matching reviews (includes question text!)
    const matchedReviews = reviews
      .filter((r) => {
        if (!q) return r.status === 'needs_review' || r.status === 'pow_wow'
        const qText = (r.questions || []).map((x) => `${x.q} ${x.options.join(' ')}`).join(' ')
        return `${r.title} ${r.id} ${r.work_order} ${r.dept} ${r.agent} ${r.thread_key} ${r.note} ${qText}`
          .toLowerCase()
          .includes(q)
      })
      .slice(0, q ? 12 : 6)

    for (const r of matchedReviews) {
      out.push({
        id: `rev-${r.id}`,
        group: 'Review',
        title: r.title,
        subtitle: [r.work_order, r.dept, r.agent, r.round_label].filter(Boolean).join(' · '),
        badge: formatStatusLabel(r.status),
        badgeClass: statusPillClass(r.status),
        onSelect: () => {
          onClose()
          onOpenReview(r.id)
        },
      })
    }

    if (q) {
      for (const d of departments) {
        if (`${d.name} ${d.id} ${d.agents.join(' ')}`.toLowerCase().includes(q)) {
          out.push({
            id: `dept-${d.id}`,
            group: 'Department',
            title: `${d.name} Department`,
            subtitle: `${d.review_count} reviews · ${d.waiting_reviews} waiting`,
            onSelect: () => {
              onClose()
              onOpenDept(d.id)
            },
          })
        }
      }
      for (const t of tickets) {
        if (`${t.id} ${t.title} ${t.details} ${t.area} ${t.filed_as}`.toLowerCase().includes(q)) {
          out.push({
            id: `tk-${t.id}`,
            group: 'Ticket',
            title: `${t.id}: ${t.title}`,
            subtitle: `${t.type} · ${t.area} · ${t.priority}`,
            badge: t.status,
            badgeClass: statusPillClass(t.status),
            onSelect: () => {
              onClose()
              if (t.review_id) onOpenReview(t.review_id)
              else onNavigate('tickets')
            },
          })
        }
      }
    }

    return out.slice(0, 20)
  }, [query, reviews, departments, tickets, waitingCount, onClose, onOpenReview, onOpenDept, onNavigate, onStartTriage, onNewTicket])

  useEffect(() => {
    setSelectedIdx(0)
  }, [query])

  useEffect(() => {
    setSelectedIdx((i) => Math.min(i, Math.max(0, items.length - 1)))
  }, [items.length])

  useEffect(() => {
    if (!open) return
    itemRefs.current[selectedIdx]?.scrollIntoView({ block: 'nearest' })
  }, [open, selectedIdx])

  if (!open) return null

  const runSelected = () => {
    const it = items[selectedIdx]
    if (it) it.onSelect()
  }

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') {
      e.preventDefault()
      onClose()
    } else if (e.key === 'ArrowDown') {
      e.preventDefault()
      setSelectedIdx((i) => Math.min(Math.max(0, items.length - 1), i + 1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setSelectedIdx((i) => Math.max(0, i - 1))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      runSelected()
    }
  }

  const iconFor = (group: CommandItem['group'], id: string) => {
    if (id === 'act-triage') return <Sparkles size={14} color="var(--orange)" />
    if (id === 'act-ticket') return <Plus size={14} color="var(--orange)" />
    if (id === 'act-needs') return <Inbox size={14} />
    if (id === 'act-reviews') return <Grid2X2 size={14} />
    if (id === 'act-board') return <LayoutDashboard size={14} />
    if (group === 'Department') return <Columns2 size={14} />
    if (group === 'Ticket') return <Ticket size={14} />
    return <ArrowRight size={14} />
  }

  return (
    <div
      className="modal-backdrop"
      onClick={onClose}
      onKeyDown={handleKeyDown}
      role="dialog"
      aria-modal="true"
      aria-label="Command palette"
    >
      <div className="palette" onClick={(e) => e.stopPropagation()}>
        <div className="palette-input-row">
          <Search size={15} className="muted" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to review, WO-###, question, department, ticket, or action…"
          />
          <kbd>ESC</kbd>
        </div>
        <div className="palette-list">
          {items.length === 0 ? (
            <div style={{ padding: 20, textAlign: 'center' }} className="muted">
              No matching reviews, departments, or tickets.
            </div>
          ) : (
            items.map((item, idx) => (
              <button
                key={item.id}
                ref={(el) => {
                  itemRefs.current[idx] = el
                }}
                type="button"
                className={`palette-item ${idx === selectedIdx ? 'active' : ''}`}
                onMouseEnter={() => setSelectedIdx(idx)}
                onClick={item.onSelect}
              >
                <span className="palette-icon">{iconFor(item.group, item.id)}</span>
                <span style={{ flex: 1, minWidth: 0, textAlign: 'left' }}>
                  <div className="palette-title">{item.title}</div>
                  {item.subtitle && <div className="palette-sub">{item.subtitle}</div>}
                </span>
                {item.badge && <span className={`pill ${item.badgeClass || ''}`}>{item.badge}</span>}
                <span className="muted mono" style={{ fontSize: 10 }}>{item.group}</span>
              </button>
            ))
          )}
        </div>
        <div className="palette-foot">
          <span><kbd>↑</kbd> <kbd>↓</kbd> navigate</span>
          <span><kbd>↵</kbd> open</span>
          <span><kbd>ESC</kbd> close</span>
        </div>
      </div>
    </div>
  )
}

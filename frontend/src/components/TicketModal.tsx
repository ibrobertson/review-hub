import { useEffect, useState } from 'react'
import { X } from 'lucide-react'
import type { DepartmentDef } from '../types'
import { api } from '../api'

interface TicketModalProps {
  open: boolean
  projectSlug: string
  projectName: string
  departments: DepartmentDef[]
  defaultArea?: string
  linkedReviewId?: string
  linkedReviewTitle?: string
  onClose: () => void
  onCreated: () => void
}

export function TicketModal({
  open,
  projectSlug,
  projectName,
  departments,
  defaultArea,
  linkedReviewId,
  linkedReviewTitle,
  onClose,
  onCreated,
}: TicketModalProps) {
  const [title, setTitle] = useState('')
  const [type, setType] = useState('task')
  const [area, setArea] = useState(defaultArea || 'unsure')
  const [priority, setPriority] = useState('soon')
  const [milestone, setMilestone] = useState('producer decides')
  const [details, setDetails] = useState('')
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    if (open) {
      setArea(defaultArea || 'unsure')
      setErr('')
    }
  }, [open, defaultArea])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  if (!open) return null

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!title.trim() || saving) return
    setSaving(true)
    setErr('')
    try {
      await api.createTicket({
        project_slug: projectSlug === 'all' ? 'mend-river' : projectSlug,
        title: title.trim(),
        type,
        area,
        priority,
        milestone,
        details: details.trim(),
        review_id: linkedReviewId || '',
      })
      setTitle('')
      setDetails('')
      onCreated()
      onClose()
    } catch (ex) {
      setErr(String(ex))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="ticket-modal-title">
      <form className="modal" onSubmit={submit}>
        <div className="modal-head">
          <span id="ticket-modal-title">New Ticket — {projectName}</span>
          <button type="button" className="btn ghost sm" onClick={onClose} aria-label="Close">
            <X size={15} />
          </button>
        </div>
        <div className="modal-body">
          <label>
            Title
            <input
              required
              autoFocus
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="One line: what you want or what's wrong"
            />
          </label>
          <div className="modal-grid-2">
            <label>
              Type
              <select value={type} onChange={(e) => setType(e.target.value)}>
                {['bug', 'idea', 'art note', 'task', 'question'].map((x) => (
                  <option key={x} value={x}>{x}</option>
                ))}
              </select>
            </label>
            <label>
              Department / Area
              <select value={area} onChange={(e) => setArea(e.target.value)}>
                <option value="unsure">unsure</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>{d.name}</option>
                ))}
                <option value="kit">kit</option>
              </select>
            </label>
            <label>
              Priority
              <select value={priority} onChange={(e) => setPriority(e.target.value)}>
                {['now', 'soon', 'later'].map((x) => (
                  <option key={x} value={x}>{x}</option>
                ))}
              </select>
            </label>
            <label>
              Milestone
              <select value={milestone} onChange={(e) => setMilestone(e.target.value)}>
                {['producer decides', 'M1', 'M2', 'M3', 'M4', 'M5', 'M6', 'parked'].map((x) => (
                  <option key={x} value={x}>{x}</option>
                ))}
              </select>
            </label>
          </div>
          <label>
            Details
            <textarea
              rows={4}
              value={details}
              onChange={(e) => setDetails(e.target.value)}
              placeholder="What, where, why. Mention image names or timestamps if relevant."
            />
          </label>
          {linkedReviewId && (
            <div className="row-meta">
              <span className="pill blue">Linked to review: {linkedReviewTitle || linkedReviewId}</span>
            </div>
          )}
          {err && <p style={{ color: 'var(--red)', fontSize: 12 }}>{err}</p>}
        </div>
        <div className="modal-actions">
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn primary" disabled={saving}>
            {saving ? 'Saving…' : 'Create Ticket'}
          </button>
        </div>
      </form>
    </div>
  )
}

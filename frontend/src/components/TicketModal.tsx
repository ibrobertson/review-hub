import { useEffect, useState } from 'react'
import { ImagePlus, Trash2, X } from 'lucide-react'
import type { DepartmentDef, ProjectSummary } from '../types'
import { api } from '../api'

interface TicketModalProps {
  open: boolean
  projectSlug: string
  projectName: string
  projects: ProjectSummary[]
  departments: DepartmentDef[]
  milestones?: string[]
  defaultArea?: string
  linkedReviewId?: string
  linkedReviewTitle?: string
  linkedMediaFilename?: string
  initialDetailsPrefix?: string
  onClose: () => void
  onCreated: () => void
}

export function TicketModal({
  open,
  projectSlug,
  projectName,
  projects,
  departments,
  milestones = [],
  defaultArea,
  linkedReviewId,
  linkedReviewTitle,
  linkedMediaFilename,
  initialDetailsPrefix,
  onClose,
  onCreated,
}: TicketModalProps) {
  const defaultTargetSlug = projectSlug && projectSlug !== 'all' ? projectSlug : projects[0]?.slug || 'default'
  const [targetProject, setTargetProject] = useState(defaultTargetSlug)
  const [title, setTitle] = useState('')
  const [type, setType] = useState('task')
  const [area, setArea] = useState(defaultArea || 'unsure')
  const [priority, setPriority] = useState('soon')
  const [milestone, setMilestone] = useState('producer decides')
  const [details, setDetails] = useState('')
  const [attachmentDataUrl, setAttachmentDataUrl] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    if (open) {
      setTargetProject(projectSlug && projectSlug !== 'all' ? projectSlug : projects[0]?.slug || 'default')
      setArea(defaultArea || 'unsure')
      setDetails(initialDetailsPrefix || '')
      setAttachmentDataUrl(null)
      setErr('')
    }
  }, [open, defaultArea, projectSlug, projects, initialDetailsPrefix])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  // Clipboard image paste (Ctrl+V) for quick bug screenshots
  useEffect(() => {
    if (!open) return
    const onPaste = (e: ClipboardEvent) => {
      const items = e.clipboardData?.items
      if (!items) return
      for (const it of Array.from(items)) {
        if (it.type.startsWith('image/')) {
          const blob = it.getAsFile()
          if (!blob) continue
          const reader = new FileReader()
          reader.onload = () => {
            if (typeof reader.result === 'string') setAttachmentDataUrl(reader.result)
          }
          reader.readAsDataURL(blob)
          break
        }
      }
    }
    window.addEventListener('paste', onPaste)
    return () => window.removeEventListener('paste', onPaste)
  }, [open])

  if (!open) return null

  const milestoneOptions = Array.from(
    new Set(['producer decides', ...(milestones.length ? milestones : ['M1', 'M2', 'M3', 'M4', 'M5', 'M6']), 'parked']),
  )

  const handleFilePick = (file: File | undefined) => {
    if (!file || !file.type.startsWith('image/')) return
    const reader = new FileReader()
    reader.onload = () => {
      if (typeof reader.result === 'string') setAttachmentDataUrl(reader.result)
    }
    reader.readAsDataURL(file)
  }

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!title.trim() || saving) return
    setSaving(true)
    setErr('')
    try {
      await api.createTicket({
        project_slug: targetProject,
        title: title.trim(),
        type,
        area,
        priority,
        milestone,
        details: details.trim(),
        review_id: linkedReviewId || '',
        media_filename: linkedMediaFilename || '',
        attachment_data_url: attachmentDataUrl,
      })
      setTitle('')
      setDetails('')
      setAttachmentDataUrl(null)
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
          <span id="ticket-modal-title">New Ticket — {projectSlug === 'all' ? 'Choose Project' : projectName}</span>
          <button type="button" className="btn ghost sm" onClick={onClose} aria-label="Close">
            <X size={15} />
          </button>
        </div>
        <div className="modal-body">
          {(projectSlug === 'all' || projects.length > 1) && (
            <label>
              Project
              <select value={targetProject} onChange={(e) => setTargetProject(e.target.value)}>
                {projects.map((p) => (
                  <option key={p.slug} value={p.slug}>{p.name}</option>
                ))}
              </select>
            </label>
          )}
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
                {milestoneOptions.map((x) => (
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
              placeholder="What, where, why. Tip: press Ctrl+V anywhere in this dialog to attach a screenshot!"
            />
          </label>

          {/* Screenshot attachment drop / paste preview */}
          <div>
            {attachmentDataUrl ? (
              <div className="ticket-shot-preview">
                <img src={attachmentDataUrl} alt="Attached screenshot" />
                <button
                  type="button"
                  className="btn danger sm"
                  onClick={() => setAttachmentDataUrl(null)}
                  title="Remove screenshot"
                >
                  <Trash2 size={12} /> Remove
                </button>
              </div>
            ) : (
              <label className="ticket-shot-drop">
                <ImagePlus size={14} className="muted" />
                <span className="muted" style={{ fontSize: 11.5 }}>
                  Paste screenshot (<strong>Ctrl+V</strong>) or click to attach an image
                </span>
                <input
                  type="file"
                  accept="image/*"
                  style={{ display: 'none' }}
                  onChange={(e) => handleFilePick(e.target.files?.[0])}
                />
              </label>
            )}
          </div>

          {(linkedReviewId || linkedMediaFilename) && (
            <div className="row-meta">
              {linkedReviewId && (
                <span className="pill blue">Linked to review: {linkedReviewTitle || linkedReviewId}</span>
              )}
              {linkedMediaFilename && (
                <span className="pill mono">Media: {linkedMediaFilename}</span>
              )}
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

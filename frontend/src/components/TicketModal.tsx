import { useEffect, useRef, useState } from 'react'
import { ImagePlus, Trash2, X } from 'lucide-react'
import type { DepartmentDef, ProjectSummary } from '../types'
import { api, canCommentPerm, canDecidePerm } from '../api'
import { errorMessage } from '../utils'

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
  isGuestShare?: boolean
  onClose: () => void
  onCreated: (isAdvisory: boolean) => void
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
  isGuestShare = false,
  onClose,
  onCreated,
}: TicketModalProps) {
  const commentableProjects = projects.filter(
    (p) => canCommentPerm(p.my_permission) || p.slug === projectSlug,
  )
  const defaultTargetSlug =
    projectSlug && projectSlug !== 'all' ? projectSlug : commentableProjects[0]?.slug || projects[0]?.slug || 'default'
  const [targetProject, setTargetProject] = useState(defaultTargetSlug)
  const targetObj = projects.find((p) => p.slug === targetProject)
  const isAdvisory = targetObj ? !canDecidePerm(targetObj.my_permission) : isGuestShare

  const [title, setTitle] = useState('')
  const [type, setType] = useState(isAdvisory ? 'idea' : 'task')
  const [area, setArea] = useState(defaultArea || 'unsure')
  const [priority, setPriority] = useState('soon')
  const [milestone, setMilestone] = useState('producer decides')
  const [details, setDetails] = useState('')
  const [authorName, setAuthorName] = useState(() => {
    try {
      return localStorage.getItem('rh_guest_name') || ''
    } catch {
      return ''
    }
  })
  const [attachmentDataUrl, setAttachmentDataUrl] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState('')
  const wasOpenRef = useRef(false)

  // Only reset fields on open transition (false -> true) so background SSE `projects` updates never wipe in-progress typing
  useEffect(() => {
    if (open && !wasOpenRef.current) {
      const slug =
        projectSlug && projectSlug !== 'all' ? projectSlug : commentableProjects[0]?.slug || projects[0]?.slug || 'default'
      setTargetProject(slug)
      const proj = projects.find((p) => p.slug === slug)
      const adv = proj ? !canDecidePerm(proj.my_permission) : isGuestShare
      setTitle('')
      setType(adv ? 'idea' : 'task')
      setArea(defaultArea || 'unsure')
      setPriority('soon')
      setMilestone('producer decides')
      setDetails(initialDetailsPrefix || '')
      setAttachmentDataUrl(null)
      setErr('')
    }
    wasOpenRef.current = open
  }, [open, defaultArea, projectSlug, projects, commentableProjects, initialDetailsPrefix, isGuestShare])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !saving) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, saving, onClose])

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
      if (isGuestShare && authorName.trim()) {
        try {
          localStorage.setItem('rh_guest_name', authorName.trim())
        } catch {
          // ignore storage failures in private browsing
        }
      }
      await api.createTicket({
        project_slug: targetProject,
        title: title.trim(),
        type,
        area,
        priority,
        milestone: isAdvisory ? 'producer decides' : milestone,
        details: details.trim(),
        review_id: linkedReviewId || '',
        media_filename: linkedMediaFilename || '',
        attachment_data_url: attachmentDataUrl,
        author_name: isGuestShare ? authorName.trim() : '',
      })
      setTitle('')
      setDetails('')
      setAttachmentDataUrl(null)
      onCreated(isAdvisory)
      onClose()
    } catch (ex) {
      setErr(errorMessage(ex, 'Failed to submit ticket.'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="ticket-modal-title"
      onClick={() => {
        if (!saving) onClose()
      }}
    >
      <form className="modal" onSubmit={submit} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span id="ticket-modal-title">
            {isAdvisory ? 'Suggest Idea / Ticket' : 'New Ticket'} — {targetObj?.name || (projectSlug === 'all' ? 'Choose Project' : projectName)}
          </span>
          <button type="button" className="btn ghost sm" disabled={saving} onClick={onClose} aria-label="Close">
            <X size={15} />
          </button>
        </div>
        <div className="modal-body">
          {isAdvisory && (
            <div className="draft-banner" style={{ marginBottom: 4 }}>
              <span>
                Your suggestion goes into the game owner&apos;s triage queue clearly labeled with your name. They can send it to their AI agents with one click.
              </span>
            </div>
          )}
          {isGuestShare && (
            <label>
              Your Name
              <input
                value={authorName}
                onChange={(e) => setAuthorName(e.target.value)}
                placeholder="Your name (shown to the game owner)"
              />
            </label>
          )}
          {(projectSlug === 'all' || commentableProjects.length > 1) && !linkedReviewId && (
            <label>
              Game / Project
              <select value={targetProject} onChange={(e) => setTargetProject(e.target.value)}>
                {commentableProjects.map((p) => (
                  <option key={p.slug} value={p.slug}>
                    {p.name}{p.my_permission !== 'owner' ? ' (Friend game — idea)' : ''}
                  </option>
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
              placeholder={isAdvisory ? 'One line: your idea, feedback, or bug spotted' : "One line: what you want or what's wrong"}
            />
          </label>
          <div className="modal-grid-2">
            <label>
              Type
              <select value={type} onChange={(e) => setType(e.target.value)}>
                {['idea', 'bug', 'art note', 'task', 'question'].map((x) => (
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
            {!isAdvisory && (
              <label>
                Milestone
                <select value={milestone} onChange={(e) => setMilestone(e.target.value)}>
                  {milestoneOptions.map((x) => (
                    <option key={x} value={x}>{x}</option>
                  ))}
                </select>
              </label>
            )}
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
            {saving ? 'Saving…' : isAdvisory ? 'Send Idea to Triage' : 'Create Ticket'}
          </button>
        </div>
      </form>
    </div>
  )
}

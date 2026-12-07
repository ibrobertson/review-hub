import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  Box,
  Check,
  ChevronLeft,
  ChevronRight,
  Code2,
  Download,
  FileText,
  Film,
  Image as ImageIcon,
  MessageSquare,
  Music,
  Paperclip,
  Trash2,
  X,
} from 'lucide-react'
import type { AnswerItem, MediaItem, RedlineEntry, ReviewDetailPayload } from '../types'
import { api, formatRelativeTime, formatStatusLabel, statusPillClass } from '../api'
import { MarkdownView } from './MarkdownView'
import { RedlineStudio } from './RedlineStudio'

interface ReviewDetailProps {
  reviewId: string
  projectName: string
  triage: boolean
  triageRemaining: number
  onBack: () => void
  onOpenReview: (id: string) => void
  onTriageNext: () => void
  onMutated: (toast: string) => void
}

interface QuestionDraft {
  choice: string // option text, '__other', or ''
  other: string
  comment: string
  powWow: boolean
}

export function ReviewDetail({
  reviewId,
  projectName,
  triage,
  triageRemaining,
  onBack,
  onOpenReview,
  onTriageNext,
  onMutated,
}: ReviewDetailProps) {
  const [data, setData] = useState<ReviewDetailPayload | null>(null)
  const [loading, setLoading] = useState(true)
  const [mode, setMode] = useState<'grid' | 'side' | 'wipe'>('grid')
  const [wipePos, setWipePos] = useState(50)
  const [leftIdx, setLeftIdx] = useState(0)
  const [rightIdx, setRightIdx] = useState(1)
  const wipeRef = useRef<HTMLDivElement>(null)
  const [wipeWidth, setWipeWidth] = useState(800)

  const [studioIdx, setStudioIdx] = useState<number | null>(null)
  const [previewRedline, setPreviewRedline] = useState<RedlineEntry | null>(null)

  const [openAttId, setOpenAttId] = useState<number | null>(null)
  const [attTexts, setAttTexts] = useState<Record<number, { text: string; kind: string; truncated: boolean }>>({})

  const [drafts, setDrafts] = useState<QuestionDraft[]>([])
  const [generalComment, setGeneralComment] = useState('')
  const [editing, setEditing] = useState(true)
  const [submitting, setSubmitting] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const res = await api.getReview(reviewId)
      setData(res)
      const latest = res.feedback_history[0]
      const qs = res.review.questions || []
      if (latest) {
        setDrafts(
          qs.map((q, i) => {
            const prev = latest.answers.find((a) => a.q_index === i)
            if (!prev) {
              const def = q.proposal >= 0 && q.options[q.proposal] ? q.options[q.proposal] : q.options.length ? '' : '__other'
              return { choice: def, other: '', comment: '', powWow: false }
            }
            if (prev.pow_wow) {
              const def = q.proposal >= 0 && q.options[q.proposal] ? q.options[q.proposal] : ''
              return { choice: def, other: '', comment: prev.comment || '', powWow: true }
            }
            if (q.options.length === 0) {
              return { choice: '__other', other: prev.answer || '', comment: prev.comment || '', powWow: false }
            }
            if (q.options.includes(prev.answer)) {
              return { choice: prev.answer, other: '', comment: prev.comment || '', powWow: false }
            }
            return {
              choice: '__other',
              other: (prev.answer || '').replace(/^Other:\s*/i, ''),
              comment: prev.comment || '',
              powWow: false,
            }
          }),
        )
        setGeneralComment(latest.general_comment || '')
        setEditing(false)
      } else {
        setDrafts(
          qs.map((q) => ({
            choice: q.proposal >= 0 && q.options[q.proposal] ? q.options[q.proposal] : q.options.length ? '' : '__other',
            other: '',
            comment: '',
            powWow: false,
          })),
        )
        setGeneralComment('')
        setEditing(true)
      }
      setLeftIdx(0)
      setRightIdx(1)
      setMode('grid')
      setOpenAttId(null)
    } finally {
      setLoading(false)
    }
  }, [reviewId])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    if (!wipeRef.current) return
    const obs = new ResizeObserver((entries) => {
      for (const e of entries) setWipeWidth(e.contentRect.width)
    })
    obs.observe(wipeRef.current)
    return () => obs.disconnect()
  }, [mode, data])

  const buildAnswers = useCallback((): AnswerItem[] => {
    if (!data) return []
    return data.review.questions.map((q, i) => {
      const d = drafts[i] || { choice: '', other: '', comment: '', powWow: false }
      if (d.powWow) {
        return { q_index: i, question: q.q, answer: 'POW WOW', is_proposal: false, pow_wow: true, comment: d.comment.trim() }
      }
      let ans = d.choice
      if (ans === '__other') {
        ans = q.options.length > 0 ? (d.other.trim() ? `Other: ${d.other.trim()}` : '') : d.other.trim()
      }
      const isProposal = q.proposal >= 0 && q.options[q.proposal] === ans
      return { q_index: i, question: q.q, answer: ans, is_proposal: isProposal, pow_wow: false, comment: d.comment.trim() }
    })
  }, [data, drafts])

  const submit = useCallback(
    async (decision: 'approved' | 'changes_requested' | 'answered', advance = false) => {
      if (!data || submitting) return
      setSubmitting(true)
      try {
        await api.submitFeedback(data.review.id, {
          answers: buildAnswers(),
          general_comment: generalComment.trim(),
          decision,
        })
        onMutated(decision === 'approved' ? 'Approved & saved' : decision === 'changes_requested' ? 'Changes requested' : 'Feedback saved')
        if (advance) {
          onTriageNext()
        } else {
          await load()
        }
      } catch (ex) {
        alert(`Failed to save feedback: ${ex}`)
      } finally {
        setSubmitting(false)
      }
    },
    [data, submitting, buildAnswers, generalComment, onMutated, onTriageNext, load],
  )

  // Keyboard shortcuts (triage + older/newer)
  useEffect(() => {
    if (!data || studioIdx !== null) return
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        e.preventDefault()
        submit(data.review.questions.length ? 'answered' : 'approved', triage)
        return
      }
      if (['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName)) return
      if (triage && /^[1-4]$/.test(e.key) && data.review.questions.length > 0) {
        const opt = data.review.questions[0].options[Number(e.key) - 1]
        if (opt) {
          setEditing(true)
          setDrafts((prev) => prev.map((d, i) => (i === 0 ? { ...d, choice: opt, powWow: false } : d)))
        }
      } else if (triage && e.key.toLowerCase() === 'p' && data.review.questions.length > 0) {
        setEditing(true)
        setDrafts((prev) => prev.map((d, i) => (i === 0 ? { ...d, powWow: !d.powWow } : d)))
      } else if (!triage && e.key === 'ArrowLeft' && data.nav.older_id) {
        onOpenReview(data.nav.older_id)
      } else if (!triage && e.key === 'ArrowRight' && data.nav.newer_id) {
        onOpenReview(data.nav.newer_id)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [data, studioIdx, triage, submit, onOpenReview])

  const toggleAttachment = async (att: MediaItem) => {
    if (openAttId === att.id) {
      setOpenAttId(null)
      return
    }
    setOpenAttId(att.id)
    if ((att.kind === 'markdown' || att.kind === 'code') && !attTexts[att.id]) {
      try {
        const res = await api.getMediaText(att.id)
        setAttTexts((prev) => ({ ...prev, [att.id]: res }))
      } catch {
        setAttTexts((prev) => ({ ...prev, [att.id]: { text: 'Failed to load file preview.', kind: 'code', truncated: false } }))
      }
    }
  }

  const handleDeleteRedline = async (rlId: number) => {
    if (!data || !window.confirm('Delete this redline?')) return
    await api.deleteRedline(data.review.id, rlId)
    onMutated('Redline deleted')
    await load()
  }

  if (loading || !data) {
    return (
      <div className="content detail-content">
        <p className="muted">Loading review…</p>
      </div>
    )
  }

  const { review, media, attachments, feedback_history, redlines, thread_rounds, nav } = data
  const visualMedia = media.filter((m) => m.kind === 'image' || m.kind === 'video')
  const imageMedia = media.filter((m) => m.kind === 'image')
  const audioMedia = media.filter((m) => m.kind === 'audio')
  const otherMedia = media.filter((m) => !['image', 'video', 'audio'].includes(m.kind))
  const latestFb = feedback_history[0]

  const redlineCountFor = (mediaId: number) => redlines.filter((r) => r.media_id === mediaId).length

  return (
    <div className="content detail-content">
      {/* Header */}
      <div className="detail-top">
        <button className="btn ghost" onClick={onBack} title="Back">
          <ArrowLeft size={16} />
        </button>
        <div className="detail-title">
          <div className="eyebrow">
            {projectName} / {review.dept}
            {review.work_order && (
              <>
                {' '}/ <span className="mono">{review.work_order}</span>
              </>
            )}
            {triage && (
              <span className="pill amber" style={{ marginLeft: 10 }}>
                Triage Queue · {triageRemaining} remaining
              </span>
            )}
          </div>
          <h1>{review.title}</h1>
          <div className="detail-meta">
            <span className={`pill ${statusPillClass(review.status)}`}>{formatStatusLabel(review.status)}</span>
            {review.agent && <span className="pill">{review.agent}</span>}
            <span className="pill">{review.dept}</span>
            {review.work_order && <span className="pill mono">{review.work_order}</span>}
            {review.round_label && <span className="pill blue">{review.round_label}</span>}
            <span className="muted mono" style={{ fontSize: 11 }}>{review.created_at.replace('T', ' ').slice(0, 16)}</span>
          </div>
        </div>

        <div className="detail-nav">
          {thread_rounds.length > 1 && (
            <select
              aria-label="Switch iteration round"
              value={review.id}
              onChange={(e) => onOpenReview(e.target.value)}
              style={{ maxWidth: 260, fontSize: 12 }}
            >
              {thread_rounds.map((r, i) => (
                <option key={r.id} value={r.id}>
                  {r.round_label || r.title} {i === 0 ? '(latest)' : ''} — {formatStatusLabel(r.status)}
                </option>
              ))}
            </select>
          )}
          <button
            className="btn sm"
            disabled={!nav.older_id}
            onClick={() => nav.older_id && onOpenReview(nav.older_id)}
            title="Older in department (←)"
          >
            <ChevronLeft size={13} /> Older
          </button>
          <span className="muted mono" style={{ fontSize: 11 }}>
            {nav.position}/{nav.total_in_dept}
          </span>
          <button
            className="btn sm"
            disabled={!nav.newer_id}
            onClick={() => nav.newer_id && onOpenReview(nav.newer_id)}
            title="Newer in department (→)"
          >
            Newer <ChevronRight size={13} />
          </button>
        </div>
      </div>

      {/* Main 2-column workspace */}
      <div className="workspace-grid">
        {/* Left: Media, Compare, Audio, Attachments */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="panel">
            <div className="panel-heading">
              <span>
                Media & Visuals{' '}
                <span className="muted mono" style={{ fontWeight: 400, marginLeft: 6 }}>
                  {media.length} file{media.length === 1 ? '' : 's'}
                </span>
              </span>
              {imageMedia.length >= 2 && (
                <div style={{ display: 'flex', gap: 5 }}>
                  {([
                    ['grid', 'Grid'],
                    ['side', 'Side-by-Side'],
                    ['wipe', 'Before / After Wipe'],
                  ] as const).map(([m, lbl]) => (
                    <button
                      key={m}
                      className={`btn sm ${mode === m ? 'primary' : 'ghost'}`}
                      onClick={() => setMode(m)}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
              )}
            </div>

            {mode === 'wipe' && imageMedia.length >= 2 ? (
              <div className="wipe-wrap">
                <div className="wipe-controls">
                  <span className="muted" style={{ fontSize: 11.5 }}>Left (Before):</span>
                  <select value={leftIdx} onChange={(e) => setLeftIdx(Number(e.target.value))} style={{ fontSize: 12 }}>
                    {imageMedia.map((im, i) => (
                      <option key={im.id} value={i}>{im.caption || im.filename}</option>
                    ))}
                  </select>
                  <span className="muted" style={{ fontSize: 11.5 }}>Right (After):</span>
                  <select value={rightIdx} onChange={(e) => setRightIdx(Number(e.target.value))} style={{ fontSize: 12 }}>
                    {imageMedia.map((im, i) => (
                      <option key={im.id} value={i}>{im.caption || im.filename}</option>
                    ))}
                  </select>
                </div>
                <div className="wipe-stage" ref={wipeRef}>
                  <img src={imageMedia[rightIdx]?.url} alt="Right comparison" />
                  <div className="wipe-overlay" style={{ width: `${wipePos}%` }}>
                    <img
                      src={imageMedia[leftIdx]?.url}
                      alt="Left comparison"
                      style={{ width: wipeWidth }}
                    />
                  </div>
                </div>
                <input
                  className="wipe-slider"
                  type="range"
                  min={2}
                  max={98}
                  value={wipePos}
                  onChange={(e) => setWipePos(Number(e.target.value))}
                />
              </div>
            ) : (
              <>
                {visualMedia.length > 0 && (
                  <div className={`media-grid ${visualMedia.length === 1 && mode === 'grid' ? 'single' : ''}`}>
                    {(mode === 'side' ? imageMedia.slice(0, 2) : visualMedia).map((m) => {
                      const idxInVisual = visualMedia.findIndex((x) => x.id === m.id)
                      const rlCount = redlineCountFor(m.id)
                      return (
                        <button
                          key={m.id}
                          className="media-card"
                          onClick={() => setStudioIdx(idxInVisual)}
                          title="Click to inspect, zoom, or annotate"
                        >
                          {m.kind === 'video' ? (
                            <video src={m.url} loop muted autoPlay playsInline preload="metadata" />
                          ) : (
                            <img src={m.url} alt={m.caption || m.filename} loading="lazy" />
                          )}
                          <div className="media-caption">
                            <span>{m.caption || m.filename}</span>
                            <span style={{ display: 'flex', gap: 5, flex: 'none' }}>
                              {m.kind === 'video' && (
                                <span className="pill blue"><Film size={10} /> Clip</span>
                              )}
                              {rlCount > 0 && (
                                <span className="pill red">{rlCount} redline{rlCount > 1 ? 's' : ''}</span>
                              )}
                            </span>
                          </div>
                        </button>
                      )
                    })}
                  </div>
                )}

                {audioMedia.length > 0 && (
                  <div style={{ padding: 13, display: 'flex', flexDirection: 'column', gap: 10 }}>
                    {audioMedia.map((a) => (
                      <div className="audio-card" key={a.id}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <Music size={15} color="var(--orange)" />
                          <strong>{a.caption || a.filename}</strong>
                          <span className="muted mono" style={{ marginLeft: 'auto', fontSize: 11 }}>{a.filename}</span>
                        </div>
                        <audio controls src={a.url} preload="metadata" />
                      </div>
                    ))}
                  </div>
                )}

                {otherMedia.length > 0 && (
                  <div style={{ padding: 13, display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {otherMedia.map((m) => (
                      <div className="audio-card" key={m.id} style={{ flexDirection: 'row', alignItems: 'center' }}>
                        <Box size={16} color="var(--blue)" />
                        <div>
                          <strong>{m.caption || m.filename}</strong>
                          <div className="muted mono" style={{ fontSize: 11 }}>{m.filename} · {m.kind}</div>
                        </div>
                        <a className="btn sm" style={{ marginLeft: 'auto', textDecoration: 'none' }} href={m.url} download={m.filename}>
                          <Download size={12} /> Download
                        </a>
                      </div>
                    ))}
                  </div>
                )}

                {media.length === 0 && (
                  <div style={{ padding: 24, textAlign: 'center' }} className="muted">
                    <ImageIcon size={20} style={{ marginBottom: 6 }} />
                    <div>Text-only review (no images or clips attached).</div>
                  </div>
                )}
              </>
            )}

            {/* Attached reference files */}
            {attachments.length > 0 && (
              <>
                <div className="panel-heading" style={{ borderTop: '1px solid var(--line)' }}>
                  <span>Attachments ({attachments.length})</span>
                  <Paperclip size={14} className="muted" />
                </div>
                {attachments.map((att) => {
                  const isOpen = openAttId === att.id
                  const loaded = attTexts[att.id]
                  const canPreview = att.kind === 'markdown' || att.kind === 'code' || att.kind === 'audio'
                  return (
                    <div key={att.id}>
                      <div className="attachment-row" style={{ cursor: canPreview ? 'pointer' : 'default' }} onClick={() => canPreview && toggleAttachment(att)}>
                        {att.kind === 'markdown' ? <FileText size={15} color="var(--blue)" /> : att.kind === 'audio' ? <Music size={15} color="var(--orange)" /> : <Code2 size={15} className="muted" />}
                        <span style={{ flex: 1 }}>
                          <strong style={{ fontSize: 12.5 }}>{att.filename}</strong>
                          {att.caption && att.caption !== 'Attached file' && att.caption !== 'attached file' && (
                            <span className="muted"> — {att.caption}</span>
                          )}
                        </span>
                        {canPreview && (
                          <span className="muted" style={{ fontSize: 11 }}>{isOpen ? 'Hide' : 'Preview'}</span>
                        )}
                        <a
                          className="btn ghost sm"
                          href={att.url}
                          download={att.filename}
                          onClick={(e) => e.stopPropagation()}
                          title="Download file"
                        >
                          <Download size={13} />
                        </a>
                      </div>
                      {isOpen && (
                        <div className="attachment-preview">
                          {att.kind === 'audio' ? (
                            <audio controls src={att.url} style={{ width: '100%' }} />
                          ) : !loaded ? (
                            <span className="muted">Loading preview…</span>
                          ) : att.kind === 'markdown' ? (
                            <MarkdownView text={loaded.text} />
                          ) : (
                            <pre className="code-block">{loaded.text}</pre>
                          )}
                        </div>
                      )}
                    </div>
                  )
                })}
              </>
            )}
          </div>

          {/* Saved Redlines & Video Comments gallery */}
          {redlines.length > 0 && (
            <div className="panel">
              <div className="panel-heading">
                <span>Saved Redlines & Video Notes ({redlines.length})</span>
              </div>
              <div style={{ padding: 13 }}>
                <div className="redline-thumbs">
                  {redlines.map((rl) => (
                    <div className="redline-thumb-card" key={rl.id}>
                      {rl.image_url ? (
                        <img src={rl.image_url} alt={rl.media_filename} onClick={() => setPreviewRedline(rl)} />
                      ) : (
                        <div style={{ padding: 12, fontSize: 12 }}>
                          <div className="eyebrow" style={{ marginBottom: 6 }}>Video Comments · {rl.media_filename}</div>
                          {rl.annotations.map((c, idx) => (
                            <div key={idx} style={{ marginBottom: 4 }}>
                              <span className="pill amber mono" style={{ marginRight: 6 }}>
                                {c.t !== undefined ? `${Math.floor(c.t / 60)}:${(c.t % 60).toFixed(1).padStart(4, '0')}` : '0:00'}
                              </span>
                              {c.s || c.text}
                            </div>
                          ))}
                          {rl.overall_comment && <p className="muted" style={{ marginTop: 6 }}>{rl.overall_comment}</p>}
                        </div>
                      )}
                      <div className="redline-thumb-meta">
                        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {rl.media_filename} · {rl.collected_at ? 'Picked up' : 'Waiting for agent'}
                        </span>
                        <button className="btn ghost sm" onClick={() => handleDeleteRedline(rl.id)} title="Delete">
                          <Trash2 size={12} />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Right: Sticky Agent Note, Questions Form & Feedback History */}
        <div className="panel feedback">
          <div className="panel-heading">
            <span>Brief & Feedback</span>
            <MessageSquare size={14} className="muted" />
          </div>
          <div className="feedback-scroll">
            <div className="eyebrow">Agent Note {review.agent ? `· ${review.agent}` : ''}</div>
            <div className="feedback-note">{review.note || 'No note provided.'}</div>

            {/* Latest submitted summary banner */}
            {latestFb && !editing && (
              <div className="history-card" style={{ borderColor: '#2f5543', background: '#19231f', marginTop: 14 }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                  <span className="pill green">
                    <Check size={11} /> {formatStatusLabel(latestFb.decision)}
                  </span>
                  <span className="muted mono" style={{ fontSize: 10.5 }}>
                    {latestFb.collected_at ? `Picked up by ${latestFb.collected_by || 'agent'}` : 'Waiting for agent'} · {formatRelativeTime(latestFb.created_at)}
                  </span>
                </div>
                {latestFb.answers.map((a, i) => (
                  <div key={i} style={{ marginTop: 8, paddingTop: 7, borderTop: '1px solid var(--line-soft)' }}>
                    <div className="muted" style={{ fontSize: 11 }}>{i + 1}. {a.question}</div>
                    <div style={{ fontWeight: 600, color: a.pow_wow ? 'var(--amber)' : 'var(--text)', marginTop: 2 }}>
                      {a.pow_wow ? 'Pow Wow (discuss in chat)' : a.answer || '(blank)'}
                    </div>
                    {a.comment && <div className="muted" style={{ fontSize: 11.5, marginTop: 2 }}>Note: {a.comment}</div>}
                  </div>
                ))}
                {latestFb.general_comment && (
                  <div style={{ marginTop: 8, paddingTop: 7, borderTop: '1px solid var(--line-soft)' }}>
                    <div className="muted" style={{ fontSize: 11 }}>General note</div>
                    <div>{latestFb.general_comment}</div>
                  </div>
                )}
                <button className="btn sm" style={{ marginTop: 10 }} onClick={() => setEditing(true)}>
                  Edit Answers
                </button>
              </div>
            )}

            {/* Editable Questions Form */}
            {editing && (
              <>
                {review.questions.length > 0 && (
                  <div style={{ marginTop: 18, fontWeight: 650, fontSize: 13 }}>
                    Questions & Decisions <span className="muted mono">({review.questions.length})</span>
                  </div>
                )}

                {review.questions.map((q, i) => {
                  const d = drafts[i] || { choice: '', other: '', comment: '', powWow: false }
                  const updateDraft = (patch: Partial<QuestionDraft>) =>
                    setDrafts((prev) => prev.map((x, idx) => (idx === i ? { ...x, ...patch } : x)))
                  return (
                    <div className={`question-card ${d.powWow ? 'pow' : ''}`} key={i}>
                      <h3>
                        <span className="muted mono">0{i + 1} </span>
                        {q.q}
                      </h3>
                      <div style={{ opacity: d.powWow ? 0.38 : 1, pointerEvents: d.powWow ? 'none' : 'auto' }}>
                        {q.options.map((opt, j) => (
                          <label className="option" key={j}>
                            <input
                              type="radio"
                              name={`q-${review.id}-${i}`}
                              checked={d.choice === opt}
                              onChange={() => updateDraft({ choice: opt })}
                            />
                            <span>
                              {opt}{' '}
                              {j === q.proposal && <span className="pill green" style={{ marginLeft: 4 }}>Proposed</span>}
                            </span>
                          </label>
                        ))}

                        {q.options.length > 0 ? (
                          <>
                            <label className="option">
                              <input
                                type="radio"
                                name={`q-${review.id}-${i}`}
                                checked={d.choice === '__other'}
                                onChange={() => updateDraft({ choice: '__other' })}
                              />
                              <span>Other</span>
                            </label>
                            {d.choice === '__other' && (
                              <input
                                type="text"
                                placeholder="Type your answer..."
                                value={d.other}
                                onChange={(e) => updateDraft({ choice: '__other', other: e.target.value })}
                              />
                            )}
                          </>
                        ) : (
                          <input
                            type="text"
                            placeholder="Your answer..."
                            value={d.other}
                            onChange={(e) => updateDraft({ choice: '__other', other: e.target.value })}
                          />
                        )}
                      </div>

                      <input
                        type="text"
                        placeholder="Optional comment on this question..."
                        value={d.comment}
                        onChange={(e) => updateDraft({ comment: e.target.value })}
                      />

                      <label className="pow-toggle">
                        <input
                          type="checkbox"
                          checked={d.powWow}
                          onChange={(e) => updateDraft({ powWow: e.target.checked })}
                        />
                        Pow Wow — talk this one through in chat instead
                      </label>
                    </div>
                  )
                })}

                <div style={{ marginTop: 14 }}>
                  <div className="eyebrow" style={{ marginBottom: 4 }}>Anything else (optional)</div>
                  <textarea
                    rows={3}
                    value={generalComment}
                    onChange={(e) => setGeneralComment(e.target.value)}
                    placeholder="Overall notes, tweaks, or follow-up direction for the agent..."
                  />
                </div>
              </>
            )}

            {/* Prior feedback log (if more than 1 entry) */}
            {feedback_history.length > 1 && (
              <details style={{ marginTop: 14 }}>
                <summary className="muted" style={{ cursor: 'pointer', fontSize: 11.5 }}>
                  Previous submissions ({feedback_history.length - 1})
                </summary>
                {feedback_history.slice(1).map((fb) => (
                  <div className="history-card" key={fb.id}>
                    <div className="row-meta">
                      <span className="pill">{formatStatusLabel(fb.decision)}</span>
                      <span className="mono">{formatRelativeTime(fb.created_at)}</span>
                      <span>{fb.collected_at ? 'Picked up' : 'Superseded'}</span>
                    </div>
                    {fb.general_comment && <p style={{ marginTop: 5 }}>{fb.general_comment}</p>}
                  </div>
                ))}
              </details>
            )}
          </div>

          {editing && (
            <div className="feedback-footer">
              {review.questions.length > 0 ? (
                <>
                  <button className="btn primary" disabled={submitting} onClick={() => submit('answered', false)}>
                    {submitting ? 'Saving…' : 'Submit Answers'}
                  </button>
                  <button className="btn danger" disabled={submitting} onClick={() => submit('changes_requested', false)}>
                    Changes Needed
                  </button>
                </>
              ) : (
                <>
                  <button className="btn success" disabled={submitting} onClick={() => submit('approved', false)}>
                    <Check size={14} /> Looks Good
                  </button>
                  <button className="btn danger" disabled={submitting} onClick={() => submit('changes_requested', false)}>
                    Changes Needed
                  </button>
                </>
              )}
              {triage && (
                <button
                  className="btn primary"
                  disabled={submitting}
                  onClick={() => submit(review.questions.length ? 'answered' : 'approved', true)}
                >
                  Submit & Next →
                </button>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Full-screen Redline & Video Studio */}
      {studioIdx !== null && visualMedia.length > 0 && (
        <RedlineStudio
          reviewId={review.id}
          mediaList={visualMedia}
          initialIndex={studioIdx}
          onClose={() => setStudioIdx(null)}
          onSaved={(msg) => {
            onMutated(msg)
            load()
          }}
        />
      )}

      {/* Full-size saved redline viewer */}
      {previewRedline && (
        <div className="modal-backdrop" onClick={() => setPreviewRedline(null)}>
          <div className="studio" style={{ height: 'auto', maxHeight: '92vh' }} onClick={(e) => e.stopPropagation()}>
            <div className="studio-bar">
              <strong>Saved Redline: {previewRedline.media_filename}</strong>
              <button className="btn ghost sm" style={{ marginLeft: 'auto' }} onClick={() => setPreviewRedline(null)}>
                <X size={15} />
              </button>
            </div>
            <div style={{ overflow: 'auto', padding: 14, textAlign: 'center', background: '#141517' }}>
              <img src={previewRedline.image_url} alt={previewRedline.media_filename} style={{ maxWidth: '100%', maxHeight: '78vh' }} />
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowLeft,
  ArrowLeftRight,
  Box,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  ClipboardCopy,
  Code2,
  Columns2,
  Download,
  Edit3,
  ExternalLink,
  FileText,
  Film,
  GitBranch,
  Grid2X2,
  History,
  Image as ImageIcon,
  Layers,
  Link2,
  Lock,
  MessageSquare,
  Music,
  Paperclip,
  Plus,
  Quote,
  Send,
  Share2,
  SkipForward,
  Sparkles,
  Ticket,
  Trash2,
  Unlock,
  Users,
  X,
} from 'lucide-react'
import type { AnswerItem, AuthState, MediaItem, RedlineEntry, ReviewDetailPayload, ShareableMedia, CommunitySeed } from '../types'
import {
  api,
  canCommentPerm,
  canContributePerm,
  canDecidePerm,
  canManageProjectPerm,
  formatLeaseRemaining,
  formatRelativeTime,
  formatStatusLabel,
  statusPillClass,
} from '../api'
import { copyTextToClipboard, errorMessage, safeHttpUrl } from '../utils'
import { extractMarkdownHeadings, MarkdownView } from './MarkdownView'
import { RedlineStudio, type CapturedFrameInput } from './RedlineStudio'
import { ModelViewerCard } from './ModelViewerCard'
import { ReplyThread } from './ReplyThread'
import { AudioPlayerCard } from './AudioPlayerCard'
import { ShareModal } from './ShareModal'
import { communitySeedFor, shareablesFor } from '../communityShare'

interface ReviewDetailProps {
  reviewId: string
  projectName: string
  deptName: (id: string) => string
  auth: AuthState | null
  refreshKey?: number
  triage: boolean
  triageRemaining: number
  onBack: () => void
  onOpenReview: (id: string) => void
  onTriageNext: () => void
  onTriageSkip?: () => void
  onMutated: (toast: string) => void
  onCreateTicket?: (opts?: { mediaFilename?: string; detailsPrefix?: string }) => void
  /** Game owner posts items of this review (media, attachments, redlines) to the Community Hub. */
  onShareToCommunity?: (seed: CommunitySeed) => void
}

interface QuestionDraft {
  choice: string // option text, '__other', or ''
  other: string
  comment: string
  powWow: boolean
}

interface StoredDraft {
  drafts: QuestionDraft[]
  generalComment: string
  savedAt: number
}

const DRAFT_KEY_PREFIX = 'rh-draft:'

function loadStoredDraft(reviewId: string): StoredDraft | null {
  try {
    const raw = window.localStorage.getItem(`${DRAFT_KEY_PREFIX}${reviewId}`)
    if (!raw) return null
    return JSON.parse(raw) as StoredDraft
  } catch {
    return null
  }
}

function saveStoredDraft(reviewId: string, draft: StoredDraft) {
  try {
    window.localStorage.setItem(`${DRAFT_KEY_PREFIX}${reviewId}`, JSON.stringify(draft))
  } catch {
    // ignore quota errors
  }
}

function clearStoredDraft(reviewId: string) {
  try {
    window.localStorage.removeItem(`${DRAFT_KEY_PREFIX}${reviewId}`)
  } catch {
    // ignore
  }
}

const GRAPH_SUFFIX = /[-_. ]?(spectrogram|spectrum|waveform|wave|spec|graph|audio[-_]?check)$/i

/** Map each audio item's id to the picture made of it, matched by file name (case ignored). */
function pairAudioGraphs(audio: MediaItem[], images: MediaItem[]): Map<number, MediaItem> {
  const stem = (f: string) => f.replace(/^.*[\\/]/, '').replace(/\.[^.]+$/, '').toLowerCase()
  const byStem = new Map<string, MediaItem>()
  for (const a of audio) if (!byStem.has(stem(a.filename))) byStem.set(stem(a.filename), a)
  const out = new Map<number, MediaItem>()
  for (const img of images) {
    const s = stem(img.filename)
    const a = byStem.get(s) ?? byStem.get(s.replace(GRAPH_SUFFIX, ''))
    if (a && !out.has(a.id)) out.set(a.id, img)
  }
  return out
}

function ShareChip({
  show,
  onClick,
}: {
  show: boolean
  onClick: () => void
}) {
  if (!show) return null
  return (
    <button
      type="button"
      className="share-chip"
      title="Share to the Community Hub"
      onClick={(e) => {
        e.stopPropagation()
        onClick()
      }}
    >
      <Users size={10} /> Share
    </button>
  )
}

export function ReviewDetail({
  reviewId,
  projectName,
  deptName,
  auth,
  refreshKey = 0,
  triage,
  triageRemaining,
  onBack,
  onOpenReview,
  onTriageNext,
  onTriageSkip,
  onMutated,
  onCreateTicket,
  onShareToCommunity,
}: ReviewDetailProps) {
  const [data, setData] = useState<ReviewDetailPayload | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [submitError, setSubmitError] = useState('')
  const [shareOpen, setShareOpen] = useState(false)
  const [claimFormOpen, setClaimFormOpen] = useState(false)
  const [claimBranch, setClaimBranch] = useState('')
  const [claimPrUrl, setClaimPrUrl] = useState('')
  const [claimPaths, setClaimPaths] = useState('')
  const [claimNote, setClaimNote] = useState('')
  const [claimBusy, setClaimBusy] = useState(false)
  const [guestName, setGuestName] = useState(() => {
    try {
      return window.localStorage.getItem('rh-guest-name') || ''
    } catch {
      return ''
    }
  })

  // Media view & compare state
  const [mode, setMode] = useState<'grid' | 'side' | 'wipe'>('grid')
  const [gridCols, setGridCols] = useState<1 | 2 | 3>(2)
  const [wipePos, setWipePos] = useState(50)
  const [wiping, setWiping] = useState(false)
  const [leftSourceRoundId, setLeftSourceRoundId] = useState<string>('') // '' = current review
  const [leftIdx, setLeftIdx] = useState(0)
  const [rightIdx, setRightIdx] = useState(1)
  const wipeRef = useRef<HTMLDivElement>(null)
  const [wipeWidth, setWipeWidth] = useState(800)

  // Sibling round cache (for Cross-Round Compare + Previous Round Notes drawer)
  const [roundCache, setRoundCache] = useState<Record<string, ReviewDetailPayload>>({})
  const [showPrevRoundDrawer, setShowPrevRoundDrawer] = useState(false)

  // Redline studio modal state
  const [studioState, setStudioState] = useState<{
    index: number
    editingRedline?: RedlineEntry | null
    capturedFrame?: CapturedFrameInput | null
    /** Set when a subject card was opened: the studio steps through only that subject. */
    subject?: string
  } | null>(null)
  const [previewRedline, setPreviewRedline] = useState<RedlineEntry | null>(null)

  // Attachments & Doc review mode
  const [openAttId, setOpenAttId] = useState<number | null>(null)
  const [activeDocAttId, setActiveDocAttId] = useState<number | null>(null)
  const [attTexts, setAttTexts] = useState<Record<number, { text: string; kind: string; truncated: boolean }>>({})

  // Feedback form state
  const [drafts, setDrafts] = useState<QuestionDraft[]>([])
  const [generalComment, setGeneralComment] = useState('')
  const [editing, setEditing] = useState(true)
  const [hasUnsavedDraft, setHasUnsavedDraft] = useState(false)
  const [restoredDraft, setRestoredDraft] = useState(false)
  const [activeQIdx, setActiveQIdx] = useState(0)
  const [submitting, setSubmitting] = useState(false)
  const [copiedMsg, setCopiedMsg] = useState('')
  const [redlineRev, setRedlineRev] = useState(0)
  const loadSeqRef = useRef(0)
  const loadAbortRef = useRef<AbortController | null>(null)

  const flashCopied = (msg: string) => {
    setCopiedMsg(msg)
    window.setTimeout(() => setCopiedMsg((c) => (c === msg ? '' : c)), 2000)
  }

  const fetchRoundIfNeeded = useCallback(
    async (rid: string) => {
      if (!rid || rid === reviewId) return
      if (roundCache[rid]) return
      try {
        const res = await api.getReview(rid)
        setRoundCache((prev) => ({ ...prev, [rid]: res }))
      } catch {
        // ignore
      }
    },
    [reviewId, roundCache],
  )

  const loadAttachmentText = useCallback(async (att: MediaItem) => {
    if (att.kind !== 'markdown' && att.kind !== 'code') return
    try {
      const res = await api.getMediaText(att.id)
      setAttTexts((prev) => ({ ...prev, [att.id]: res }))
    } catch {
      setAttTexts((prev) => ({
        ...prev,
        [att.id]: { text: 'Failed to load file preview.', kind: 'code', truncated: false },
      }))
    }
  }, [])

  const load = useCallback(
    async (preserveDraft = false) => {
      const seq = ++loadSeqRef.current
      loadAbortRef.current?.abort()
      const ctrl = new AbortController()
      loadAbortRef.current = ctrl
      if (!preserveDraft) setLoading(true)
      setLoadError('')
      try {
        const res = await api.getReview(reviewId, ctrl.signal)
        if (seq !== loadSeqRef.current) return
        setData(res)
        setRedlineRev((v) => v + 1)

        if (!preserveDraft) {
          setRoundCache({})
          setAttTexts({})
          const officialHistory = res.feedback_history.filter((f) => !f.advisory)
          const latest = (res.can_decide ?? canDecidePerm(res.my_permission)) ? officialHistory[0] : undefined
          const qs = res.review.questions || []
          const stored = loadStoredDraft(reviewId)

          if (stored && stored.drafts.length === qs.length) {
            setDrafts(stored.drafts)
            setGeneralComment(stored.generalComment)
            setEditing(true)
            setHasUnsavedDraft(true)
            setRestoredDraft(true)
          } else if (latest) {
            setDrafts(
              qs.map((q, i) => {
                const prev = latest.answers.find((a) => a.q_index === i)
                if (!prev) {
                  const def =
                    q.proposal >= 0 && q.options[q.proposal] ? q.options[q.proposal] : q.options.length ? '' : '__other'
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
            setHasUnsavedDraft(false)
            setRestoredDraft(false)
          } else {
            setDrafts(
              qs.map((q) => ({
                choice:
                  q.proposal >= 0 && q.options[q.proposal] ? q.options[q.proposal] : q.options.length ? '' : '__other',
                other: '',
                comment: '',
                powWow: false,
              })),
            )
            setGeneralComment('')
            setEditing(true)
            setHasUnsavedDraft(false)
            setRestoredDraft(false)
          }

          setLeftSourceRoundId('')
          setLeftIdx(0)
          setRightIdx(res.media.filter((m) => m.kind === 'image').length > 1 ? 1 : 0)
          setMode('grid')
          setActiveQIdx(0)
          setOpenAttId(null)
          setShowPrevRoundDrawer(false)

          // Auto-expand doc review mode when there's no primary visual/audio/3D/binary media
          const nonDocMedia = res.media.filter((m) => m.kind !== 'markdown' && m.kind !== 'code')
          const docAtts = [...res.media, ...res.attachments].filter((a) => a.kind === 'markdown' || a.kind === 'code')
          if (nonDocMedia.length === 0 && docAtts.length > 0) {
            setActiveDocAttId(docAtts[0].id)
            loadAttachmentText(docAtts[0])
          } else {
            setActiveDocAttId(null)
          }
        }
      } catch (ex) {
        if (ctrl.signal.aborted || seq !== loadSeqRef.current) return
        setLoadError(errorMessage(ex, 'Could not load review.'))
      } finally {
        if (seq === loadSeqRef.current) setLoading(false)
      }
    },
    [reviewId, loadAttachmentText],
  )

  useEffect(() => {
    load(false)
    return () => {
      loadAbortRef.current?.abort()
    }
  }, [reviewId]) // eslint-disable-line react-hooks/exhaustive-deps

  // Silent refresh on external SSE events without clobbering active draft edits
  useEffect(() => {
    if (refreshKey > 0) load(true)
  }, [refreshKey]) // eslint-disable-line react-hooks/exhaustive-deps

  // Persist dirty drafts to localStorage (only when data matches current reviewId)
  useEffect(() => {
    if (!data || data.review.id !== reviewId || !hasUnsavedDraft) return
    saveStoredDraft(reviewId, { drafts, generalComment, savedAt: Date.now() })
  }, [reviewId, data, drafts, generalComment, hasUnsavedDraft])

  // Track wipe container width
  useEffect(() => {
    if (!wipeRef.current) return
    const obs = new ResizeObserver((entries) => {
      for (const e of entries) setWipeWidth(e.contentRect.width)
    })
    obs.observe(wipeRef.current)
    return () => obs.disconnect()
  }, [mode, data, leftSourceRoundId, roundCache])

  // Load sibling round when user selects it for cross-round compare or opens Previous Round drawer
  const prevRound = useMemo(() => {
    if (!data || data.thread_rounds.length <= 1) return null
    const myIdx = data.thread_rounds.findIndex((r) => r.id === data.review.id)
    if (myIdx >= 0 && myIdx + 1 < data.thread_rounds.length) return data.thread_rounds[myIdx + 1]
    return null
  }, [data])

  useEffect(() => {
    if (leftSourceRoundId) fetchRoundIfNeeded(leftSourceRoundId)
  }, [leftSourceRoundId, fetchRoundIfNeeded])

  useEffect(() => {
    if (showPrevRoundDrawer && prevRound) fetchRoundIfNeeded(prevRound.id)
  }, [showPrevRoundDrawer, prevRound, fetchRoundIfNeeded])

  const confirmLeaveIfDirty = useCallback(
    (action: () => void) => {
      if (hasUnsavedDraft && !window.confirm('You have unsaved draft answers (saved locally in this browser). Leave this review?')) {
        return
      }
      action()
    },
    [hasUnsavedDraft],
  )

  const buildAnswers = useCallback((): AnswerItem[] => {
    if (!data) return []
    return data.review.questions.map((q, i) => {
      const d = drafts[i] || { choice: '', other: '', comment: '', powWow: false }
      if (d.powWow) {
        return {
          q_index: i,
          question: q.q,
          answer: 'POW WOW',
          is_proposal: false,
          pow_wow: true,
          comment: d.comment.trim(),
        }
      }
      let ans = d.choice
      if (ans === '__other') {
        ans = q.options.length > 0 ? (d.other.trim() ? `Other: ${d.other.trim()}` : '') : d.other.trim()
      }
      const isProposal = q.proposal >= 0 && q.options[q.proposal] === ans
      return {
        q_index: i,
        question: q.q,
        answer: ans,
        is_proposal: isProposal,
        pow_wow: false,
        comment: d.comment.trim(),
      }
    })
  }, [data, drafts])

  const submit = useCallback(
    async (decision: 'approved' | 'changes_requested' | 'answered', advance = false) => {
      if (!data || submitting) return
      const isAdvisoryActor = !(data.can_decide ?? canDecidePerm(data.my_permission || 'owner'))
      if (isAdvisoryActor && auth?.kind === 'share' && !guestName.trim()) {
        setSubmitError('Please enter your name above so the creator knows who left this feedback.')
        return
      }
      setSubmitError('')
      setSubmitting(true)
      try {
        if (guestName.trim()) {
          try {
            window.localStorage.setItem('rh-guest-name', guestName.trim())
          } catch {
            // ignore
          }
        }
        await api.submitFeedback(data.review.id, {
          answers: buildAnswers(),
          general_comment: generalComment.trim(),
          decision: isAdvisoryActor ? 'answered' : decision,
          author_name: auth?.kind === 'share' ? guestName.trim() : undefined,
        })
        clearStoredDraft(data.review.id)
        setHasUnsavedDraft(false)
        setRestoredDraft(false)
        onMutated(
          isAdvisoryActor
            ? data.my_permission === 'trusted' || data.my_permission === 'contributor'
              ? 'Feedback sent to the team inbox'
              : 'Advisory feedback shared with creator'
            : decision === 'approved'
              ? 'Approved & saved'
              : decision === 'changes_requested'
                ? 'Changes requested'
                : 'Feedback saved',
        )
        if (advance && !isAdvisoryActor) {
          onTriageNext()
        } else {
          await load(false)
        }
      } catch (ex) {
        setSubmitError(String(ex))
      } finally {
        setSubmitting(false)
      }
    },
    [data, submitting, buildAnswers, generalComment, onMutated, onTriageNext, load, auth, guestName],
  )

  const acceptAllProposals = useCallback(() => {
    if (!data) return
    setEditing(true)
    setHasUnsavedDraft(true)
    setDrafts((prev) =>
      data.review.questions.map((q, i) => {
        const cur = prev[i] || { choice: '', other: '', comment: '', powWow: false }
        if (q.proposal >= 0 && q.options[q.proposal]) {
          return { ...cur, choice: q.options[q.proposal], powWow: false }
        }
        return cur
      }),
    )
  }, [data])

  const updateQuestionDraft = (idx: number, patch: Partial<QuestionDraft>) => {
    setHasUnsavedDraft(true)
    setDrafts((prev) => prev.map((x, i) => (i === idx ? { ...x, ...patch } : x)))
  }

  // Multi-question keyboard shortcuts (works in both Triage and normal mode!)
  useEffect(() => {
    if (!data || studioState !== null || shareOpen) return
    const perm = data.my_permission || (auth?.is_privileged ? 'owner' : 'viewer')
    const canDec = data.can_decide ?? canDecidePerm(perm)
    const canComm = canCommentPerm(perm)
    const onKey = (e: KeyboardEvent) => {
      if (previewRedline) {
        if (e.key === 'Escape') {
          e.preventDefault()
          setPreviewRedline(null)
        }
        return
      }
      if (document.querySelector('.modal-backdrop')) return
      const t = e.target as HTMLElement | null
      const tag = t?.tagName || ''
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        if (canComm && (editing || !canDec)) {
          e.preventDefault()
          submit(data.review.questions.length ? 'answered' : 'approved', triage)
        }
        return
      }
      if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) return
      if (e.metaKey || e.ctrlKey || e.altKey) return
      const qCount = data.review.questions.length
      if (qCount > 0 && e.key.toLowerCase() === 'j') {
        e.preventDefault()
        setActiveQIdx((i) => Math.min(qCount - 1, i + 1))
      } else if (qCount > 0 && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setActiveQIdx((i) => Math.max(0, i - 1))
      } else if (canComm && /^[1-5]$/.test(e.key) && qCount > 0) {
        const q = data.review.questions[activeQIdx]
        const opt = q?.options[Number(e.key) - 1]
        if (opt) {
          setEditing(true)
          setHasUnsavedDraft(true)
          setDrafts((prev) => prev.map((d, i) => (i === activeQIdx ? { ...d, choice: opt, powWow: false } : d)))
        }
      } else if (canDec && e.key.toLowerCase() === 'p' && qCount > 0) {
        setEditing(true)
        setHasUnsavedDraft(true)
        setDrafts((prev) => prev.map((d, i) => (i === activeQIdx ? { ...d, powWow: !d.powWow } : d)))
      } else if (triage && e.key.toLowerCase() === 's' && onTriageSkip) {
        e.preventDefault()
        onTriageSkip()
      } else if (!triage && e.key === 'ArrowLeft' && data.nav.older_id) {
        confirmLeaveIfDirty(() => onOpenReview(data.nav.older_id!))
      } else if (!triage && e.key === 'ArrowRight' && data.nav.newer_id) {
        confirmLeaveIfDirty(() => onOpenReview(data.nav.newer_id!))
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [data, auth, studioState, shareOpen, previewRedline, editing, triage, submit, onOpenReview, onTriageSkip, activeQIdx, confirmLeaveIfDirty])

  const toggleAttachment = async (att: MediaItem) => {
    if (openAttId === att.id) {
      setOpenAttId(null)
      return
    }
    setOpenAttId(att.id)
    if ((att.kind === 'markdown' || att.kind === 'code') && !attTexts[att.id]) {
      await loadAttachmentText(att)
    }
  }

  const handleDeleteRedline = async (rlId: number) => {
    if (!data || !window.confirm('Delete this redline?')) return
    setSubmitError('')
    try {
      await api.deleteRedline(data.review.id, rlId)
      onMutated('Redline deleted')
      await load(true)
    } catch (ex) {
      setSubmitError(errorMessage(ex, 'Could not delete redline.'))
    }
  }

  const handleStatusChange = async (newStatus: string) => {
    if (!data || newStatus === data.review.status) return
    setSubmitError('')
    try {
      await api.updateReview(data.review.id, { status: newStatus })
      onMutated(`Status changed to ${formatStatusLabel(newStatus)}`)
      await load(true)
    } catch (ex) {
      setSubmitError(errorMessage(ex, 'Could not update review status.'))
    }
  }

  const quoteSelectionToComment = () => {
    const sel = window.getSelection()?.toString().trim()
    if (!sel) {
      flashCopied('Highlight text first to quote')
      return
    }
    const quoted = sel
      .split('\n')
      .map((l) => `> ${l}`)
      .join('\n')
    setEditing(true)
    setHasUnsavedDraft(true)
    setGeneralComment((prev) => (prev ? `${prev}\n\n${quoted}\n` : `${quoted}\n`))
    flashCopied('Quoted into comment')
  }

  const copyReviewLink = async () => {
    const ok = await copyTextToClipboard(window.location.href)
    flashCopied(ok ? 'Link copied' : 'Copy failed')
  }

  const copyPowWowPrompt = async () => {
    if (!data) return
    const latest = data.feedback_history.filter((f) => !f.advisory)[0]
    const pwQs = latest?.answers.filter((a) => a.pow_wow).map((a) => `- ${a.question}${a.comment ? ` (${a.comment})` : ''}`) || []
    const text = [
      `Pow wow on review ${data.review.id} (${data.review.title}):`,
      ...(pwQs.length ? pwQs : ['(Flagged for discussion)']),
    ].join('\n')
    const ok = await copyTextToClipboard(text)
    flashCopied(ok ? 'Pow Wow prompt copied' : 'Copy failed')
  }

  const updateWipeFromPointer = (clientX: number) => {
    const el = wipeRef.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    if (rect.width <= 0) return
    const pct = Math.max(2, Math.min(98, ((clientX - rect.left) / rect.width) * 100))
    setWipePos(Math.round(pct))
  }

  const docAttachments = useMemo(
    () =>
      [...(data?.media || []), ...(data?.attachments || [])].filter(
        (a) => a.kind === 'markdown' || a.kind === 'code',
      ),
    [data],
  )
  const activeDocAtt = docAttachments.find((a) => a.id === activeDocAttId) || docAttachments[0]
  const activeDocLoaded = activeDocAtt ? attTexts[activeDocAtt.id] : undefined
  const docHeadings = useMemo(
    () => (activeDocAtt?.kind === 'markdown' && activeDocLoaded?.text ? extractMarkdownHeadings(activeDocLoaded.text) : []),
    [activeDocAtt, activeDocLoaded],
  )

  if ((loading && !data) || (data && data.review.id !== reviewId && loading)) {
    return (
      <div className="content detail-content">
        <p className="muted">Loading review…</p>
      </div>
    )
  }
  if (loadError && !data) {
    return (
      <div className="content detail-content">
        <div className="panel" style={{ padding: 24 }}>
          <h2 style={{ marginBottom: 8 }}>Couldn't load review</h2>
          <p className="muted" style={{ marginBottom: 14 }}>{loadError}</p>
          <div style={{ display: 'flex', gap: 8 }}>
            <button className="btn" onClick={onBack}>Back</button>
            <button className="btn primary" onClick={() => load(false)}>Retry</button>
          </div>
        </div>
      </div>
    )
  }
  if (!data) return null

  const { review, media, attachments, feedback_history, redlines, tickets, thread_rounds, nav } = data
  const myPerm = data.my_permission || (auth?.is_privileged ? 'owner' : 'viewer')
  const isOwner = data.can_decide ?? canDecidePerm(myPerm)
  const canContribute = data.can_contribute ?? canContributePerm(myPerm)
  const canManage = canManageProjectPerm(myPerm)
  const canComment = myPerm !== 'viewer'
  const canReply = data.can_reply ?? canComment
  const activeClaim = data.active_claim || null
  const pathWarnings = data.path_warnings || []
  const isClaimHolder = Boolean(activeClaim && auth?.user?.id && activeClaim.claimed_by_user_id === auth.user.id)

  const handleCheckout = async (e: React.FormEvent) => {
    e.preventDefault()
    if (claimBusy) return
    setClaimBusy(true)
    try {
      const paths = claimPaths
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)
      const res = await api.createClaim({
        project_slug: review.project_slug,
        target_type: 'review',
        target_id: review.id,
        work_order: review.work_order || '',
        dept: review.dept || '',
        branch: claimBranch.trim(),
        pr_url: claimPrUrl.trim(),
        paths,
        note: claimNote.trim(),
      })
      setClaimFormOpen(false)
      setClaimBranch('')
      setClaimPrUrl('')
      setClaimPaths('')
      setClaimNote('')
      if (res.path_warnings?.length) {
        onMutated(`Checked out (warning: ${res.path_warnings.length} path overlap${res.path_warnings.length > 1 ? 's' : ''})`)
      } else {
        onMutated('Checked out for 24h')
      }
      await load(true)
    } catch (ex) {
      setSubmitError(String(ex).replace(/^Error:\s*\d+:\s*/, ''))
    } finally {
      setClaimBusy(false)
    }
  }

  const handleReleaseClaim = async () => {
    if (!activeClaim || claimBusy) return
    setClaimBusy(true)
    try {
      await api.releaseClaim(activeClaim.id)
      onMutated('Checkout released')
      await load(true)
    } catch (ex) {
      setSubmitError(String(ex).replace(/^Error:\s*\d+:\s*/, ''))
    } finally {
      setClaimBusy(false)
    }
  }

  const handleCompleteClaim = async () => {
    if (!activeClaim || claimBusy) return
    setClaimBusy(true)
    try {
      await api.completeClaim(activeClaim.id)
      onMutated('Checkout marked merged/completed')
      await load(true)
    } catch (ex) {
      setSubmitError(String(ex).replace(/^Error:\s*\d+:\s*/, ''))
    } finally {
      setClaimBusy(false)
    }
  }
  const replyProps = {
    isOwner,
    currentUserId: auth?.user?.id ?? null,
    guestName: auth?.kind === 'share' ? guestName.trim() : '',
    onChanged: (msg: string) => {
      onMutated(msg)
      load(true)
    },
  }
  const officialFeedback = feedback_history.filter((f) => !f.advisory)
  const advisoryFeedback = feedback_history.filter((f) => f.advisory)
  // Sound reviews: the sound is what gets judged, so players come first. A picture named after a
  // sound (hammer_1.png, hammer_1_spectrogram.png beside hammer_1.wav) is that sound's graph: it is
  // folded into the player instead of filling the picture grid.
  const audioMedia = media.filter((m) => m.kind === 'audio')
  const audioGraphs = pairAudioGraphs(audioMedia, media.filter((m) => m.kind === 'image'))
  const pairedGraphIds = new Set([...audioGraphs.values()].map((g) => g.id))
  const visualMedia = media.filter((m) => (m.kind === 'image' || m.kind === 'video') && !pairedGraphIds.has(m.id))
  const imageMedia = visualMedia.filter((m) => m.kind === 'image')
  // Subject galleries: images and clips that share a subject collapse into one card
  // (in first-appearance order); everything else stays one card per file.
  type GridEntry =
    | { type: 'single'; m: MediaItem; idx: number }
    | { type: 'subject'; subject: string; items: MediaItem[] }
  const gridEntries: GridEntry[] = []
  {
    const bySubject = new Map<string, MediaItem[]>()
    visualMedia.forEach((m, idx) => {
      const subj = (m.subject || '').trim()
      if (!subj) {
        gridEntries.push({ type: 'single', m, idx })
        return
      }
      const existing = bySubject.get(subj)
      if (existing) existing.push(m)
      else {
        const items = [m]
        bySubject.set(subj, items)
        gridEntries.push({ type: 'subject', subject: subj, items })
      }
    })
  }
  const studioSubject = studioState?.subject
  const studioMedia = studioSubject
    ? visualMedia.filter((m) => (m.subject || '').trim() === studioSubject)
    : visualMedia
  const model3dMedia = media.filter((m) => m.kind === 'model3d')
  const otherMedia = media.filter((m) => !['image', 'video', 'audio', 'model3d'].includes(m.kind))

  // ---- Community Hub sharing (game owners): every item gets a Share button ----
  const canShare = isOwner && Boolean(onShareToCommunity)
  const shareables: ShareableMedia[] = shareablesFor(data)
  const shareKeys = new Set(shareables.map((x) => `${x.source}:${x.id}`))
  const shareToCommunity = (selected: string[], caption = '') => {
    if (!onShareToCommunity) return
    onShareToCommunity(communitySeedFor(data, projectName, selected, caption))
  }
  const canEditRedline = (rl: RedlineEntry) =>
    rl.review_id === review.id &&
    !rl.collected_at &&
    rl.kind !== 'audio_comments' &&
    (isOwner || (auth?.kind === 'friend' && rl.author_user_id === auth.user?.id && rl.advisory))
  const canDeleteRedline = (rl: RedlineEntry) =>
    rl.review_id === review.id &&
    (isOwner || (auth?.kind === 'friend' && rl.author_user_id === auth.user?.id && rl.advisory))
  const safeReviewPrUrl = safeHttpUrl(review.pr_url)
  const safeClaimPrUrl = safeHttpUrl(activeClaim?.pr_url)
  const nonDocMedia = media.filter((m) => m.kind !== 'markdown' && m.kind !== 'code')
  const isDocReviewMode = nonDocMedia.length === 0 && docAttachments.length > 0
  const latestFb = officialFeedback[0]

  // Images available for Left side of compare (current review OR chosen previous round!)
  const leftPool: MediaItem[] =
    leftSourceRoundId && roundCache[leftSourceRoundId]
      ? roundCache[leftSourceRoundId].media.filter((m) => m.kind === 'image')
      : imageMedia
  const leftImg = leftPool[Math.min(leftIdx, Math.max(0, leftPool.length - 1))]
  const rightImg = imageMedia[Math.min(rightIdx, Math.max(0, imageMedia.length - 1))]
  const canCompare = imageMedia.length >= 2 || (imageMedia.length >= 1 && thread_rounds.length > 1)

  const redlineCountFor = (mediaId: number) => redlines.filter((r) => r.media_id === mediaId).length
  const hasAnyProposal = review.questions.some((q) => q.proposal >= 0 && q.options[q.proposal])
  const prevRoundDetail = prevRound ? roundCache[prevRound.id] : null

  return (
    <div className="content detail-content">
      {/* Header */}
      <div className="detail-top">
        <button className="btn ghost" onClick={() => confirmLeaveIfDirty(onBack)} title="Back">
          <ArrowLeft size={16} />
        </button>
        <div className="detail-title">
          <div className="eyebrow">
            {projectName} / {deptName(review.dept)}
            {review.work_order && (
              <>
                {' '}/ <span className="mono">{review.work_order}</span>
              </>
            )}
            {triage && (
              <span className="pill amber" style={{ marginLeft: 10 }}>
                Triage Queue · {triageRemaining} waiting
              </span>
            )}
          </div>
          <h1>{review.title}</h1>
          <div className="detail-meta">
            {isOwner ? (
              <select
                aria-label="Review status"
                className={`status-select ${statusPillClass(review.status)}`}
                value={review.status}
                onChange={(e) => handleStatusChange(e.target.value)}
              >
                <option value="needs_review">Needs Review</option>
                <option value="pow_wow">Pow Wow</option>
                <option value="changes_requested">Changes Requested</option>
                <option value="answered">Answered</option>
                <option value="approved">Approved</option>
                <option value="superseded">Superseded</option>
              </select>
            ) : (
              <span className={`pill ${myPerm === 'contributor' ? 'blue' : myPerm === 'trusted' ? 'green' : myPerm === 'commenter' ? 'amber' : 'blue'}`}>
                {myPerm === 'contributor'
                  ? 'Team · Contributor (can check out & upload rounds)'
                  : myPerm === 'trusted'
                    ? 'Shared · Trusted Commenter (goes straight to agents)'
                    : myPerm === 'commenter'
                      ? 'Shared · Advisory Commenter'
                      : 'Shared · Read-Only Viewer'}
              </span>
            )}
            {review.agent && <span className="pill">{review.agent}</span>}
            {review.round_label && <span className="pill blue">{review.round_label}</span>}
            {review.branch && (
              <span className="pill mono" title="Git branch for this review">
                <GitBranch size={11} /> {review.branch}
              </span>
            )}
            {safeReviewPrUrl && (
              <a
                className="btn sm"
                href={safeReviewPrUrl}
                target="_blank"
                rel="noopener noreferrer"
                title="Open linked Pull Request"
              >
                <ExternalLink size={11} /> Open PR
              </a>
            )}
            <span className="muted mono" style={{ fontSize: 11 }} title={review.created_at}>
              {formatRelativeTime(review.created_at)} · {review.created_at.replace('T', ' ').slice(0, 16)}
            </span>
            {canManage && (
              <button className="btn sm" onClick={() => setShareOpen(true)} title="Share this review or thread with friends">
                <Share2 size={12} /> Share
              </button>
            )}
            {canShare && shareables.length > 0 && (
              <button
                className="btn sm"
                onClick={() =>
                  shareToCommunity(
                    visualMedia.length > 0 ? visualMedia.map((m) => `media:${m.id}`) : [...shareKeys].slice(0, 1),
                  )
                }
                title="Post items from this review to the Community Hub for everyone"
              >
                <Users size={12} /> Community
              </button>
            )}
            <button className="btn ghost sm" onClick={copyReviewLink} title="Copy direct link to this review">
              <Link2 size={12} /> Copy link
            </button>
            {isOwner && review.status === 'pow_wow' && (
              <button className="btn amber sm" onClick={copyPowWowPrompt} title="Copy Pow Wow prompt for chat">
                <ClipboardCopy size={12} /> Copy Pow Wow
              </button>
            )}
            {copiedMsg && <span className="pill green">{copiedMsg}</span>}
          </div>

          {/* Team Checkout / Claim Strip */}
          {(activeClaim || canContribute) && (
            <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 6 }}>
              {activeClaim ? (
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    flexWrap: 'wrap',
                    padding: '7px 10px',
                    borderRadius: 6,
                    background: '#191c22',
                    border: '1px solid var(--line)',
                    fontSize: 12,
                  }}
                >
                  <Lock size={13} color={review.status === 'approved' ? 'var(--green)' : 'var(--amber)'} />
                  <span>
                    <strong>
                      {review.status === 'approved'
                        ? 'Ready to merge'
                        : activeClaim.state === 'in_review'
                          ? 'In review'
                          : 'Checked out'}
                    </strong>{' '}
                    by <strong>{activeClaim.claimed_by_name}</strong>
                    {activeClaim.agent_name && <span className="muted"> ({activeClaim.agent_name})</span>}
                  </span>
                  {activeClaim.branch && (
                    <span className="pill mono">
                      <GitBranch size={10} /> {activeClaim.branch}
                    </span>
                  )}
                  {safeClaimPrUrl && (
                    <a className="btn sm" href={safeClaimPrUrl} target="_blank" rel="noopener noreferrer">
                      <ExternalLink size={11} /> PR
                    </a>
                  )}
                  {activeClaim.state === 'active' && (
                    <span className="muted mono" style={{ fontSize: 11 }}>
                      {formatLeaseRemaining(activeClaim.remaining_seconds)}
                    </span>
                  )}
                  {activeClaim.paths.length > 0 && (
                    <span className="muted mono" style={{ fontSize: 11 }} title="Declared paths">
                      paths: {activeClaim.paths.join(', ')}
                    </span>
                  )}
                  {(isClaimHolder || isOwner) && (
                    <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
                      {(review.status === 'approved' || activeClaim.state === 'in_review') && (
                        <button
                          className="btn green sm"
                          disabled={claimBusy}
                          onClick={handleCompleteClaim}
                          title="Mark branch merged and close checkout"
                        >
                          <CheckCircle2 size={12} /> Mark Merged
                        </button>
                      )}
                      <button
                        className="btn ghost sm"
                        disabled={claimBusy}
                        onClick={handleReleaseClaim}
                        title="Release checkout back to the team pool"
                      >
                        <Unlock size={12} /> Release
                      </button>
                    </div>
                  )}
                </div>
              ) : (
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <button
                    className="btn sm"
                    onClick={() => {
                      setClaimBranch(review.branch || (review.work_order ? review.work_order.toLowerCase() : ''))
                      setClaimPrUrl(review.pr_url || '')
                      setClaimFormOpen((v) => !v)
                    }}
                  >
                    <Lock size={12} /> {claimFormOpen ? 'Cancel Check Out' : 'Check Out'}
                  </button>
                  <span className="muted" style={{ fontSize: 11.5 }}>
                    Check out to lock this review/WO for your agent (24h lease) so teammates don&apos;t duplicate work.
                  </span>
                </div>
              )}

              {pathWarnings.length > 0 && (
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    padding: '6px 10px',
                    borderRadius: 6,
                    background: '#2b2416',
                    border: '1px solid #5f4b23',
                    color: '#f0cf7b',
                    fontSize: 11.5,
                  }}
                >
                  <AlertTriangle size={13} />
                  <span>
                    Path overlap warning:{' '}
                    {pathWarnings
                      .map((w) => `${w.claimed_by_name} (${w.work_order || w.target_id}: ${w.overlapping_paths.join(', ')})`)
                      .join(' · ')}
                  </span>
                </div>
              )}

              {claimFormOpen && !activeClaim && (
                <form
                  onSubmit={handleCheckout}
                  className="share-box"
                  style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}
                >
                  <input
                    placeholder="Branch (e.g. wo-130)"
                    value={claimBranch}
                    onChange={(e) => setClaimBranch(e.target.value)}
                    style={{ padding: '6px 8px', width: 140 }}
                  />
                  <input
                    placeholder="PR URL (optional)"
                    value={claimPrUrl}
                    onChange={(e) => setClaimPrUrl(e.target.value)}
                    style={{ padding: '6px 8px', minWidth: 180, flex: 1 }}
                  />
                  <input
                    placeholder="Paths (comma-separated, e.g. scenes/river.tscn)"
                    value={claimPaths}
                    onChange={(e) => setClaimPaths(e.target.value)}
                    style={{ padding: '6px 8px', minWidth: 200, flex: 1 }}
                  />
                  <input
                    placeholder="Note (optional)"
                    value={claimNote}
                    onChange={(e) => setClaimNote(e.target.value)}
                    style={{ padding: '6px 8px', width: 160 }}
                  />
                  <button type="submit" className="btn primary sm" disabled={claimBusy}>
                    <Lock size={12} /> Confirm Check Out
                  </button>
                </form>
              )}
            </div>
          )}
        </div>

        <div className="detail-nav">
          {triage && onTriageSkip && triageRemaining > 1 && (
            <button className="btn sm" onClick={onTriageSkip} title="Skip to next waiting review (S)">
              <SkipForward size={13} /> Skip
            </button>
          )}
          <button
            className="btn sm"
            disabled={!nav.older_id}
            onClick={() => nav.older_id && confirmLeaveIfDirty(() => onOpenReview(nav.older_id!))}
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
            onClick={() => nav.newer_id && confirmLeaveIfDirty(() => onOpenReview(nav.newer_id!))}
            title="Newer in department (→)"
          >
            Newer <ChevronRight size={13} />
          </button>
        </div>
      </div>

      {/* Round Timeline Bar (when part of a multi-round thread) */}
      {thread_rounds.length > 1 && (
        <div className="round-timeline">
          <span className="eyebrow" style={{ marginRight: 6 }}>
            <Layers size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
            Thread ({thread_rounds.length} rounds)
          </span>
          <div className="round-pills">
            {[...thread_rounds].reverse().map((r, idx) => {
              const isCurrent = r.id === review.id
              return (
                <button
                  key={r.id}
                  className={`round-pill ${isCurrent ? 'active' : ''}`}
                  onClick={() => !isCurrent && confirmLeaveIfDirty(() => onOpenReview(r.id))}
                  title={`${r.title} (${formatStatusLabel(r.status)})`}
                >
                  <span className={`round-dot ${statusPillClass(r.status)}`} />
                  <span>{r.round_label || `Round ${idx + 1}`}</span>
                </button>
              )
            })}
          </div>
          {prevRound && (
            <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
              <button
                className={`btn sm ${showPrevRoundDrawer ? 'selected' : 'ghost'}`}
                onClick={() => setShowPrevRoundDrawer((s) => !s)}
              >
                <History size={12} /> {showPrevRoundDrawer ? 'Hide' : 'Prev Round'} Notes
              </button>
              {imageMedia.length >= 1 && (
                <button
                  className="btn sm"
                  onClick={() => {
                    setLeftSourceRoundId(prevRound.id)
                    setLeftIdx(0)
                    setRightIdx(0)
                    setMode('wipe')
                  }}
                >
                  <Columns2 size={12} /> Compare vs {prevRound.round_label || 'Prev'}
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {/* Collapsible Previous Round Feedback & Redlines Drawer */}
      {showPrevRoundDrawer && prevRound && (
        <div className="panel prev-round-drawer">
          <div className="panel-heading">
            <span>
              <History size={13} style={{ verticalAlign: -2, marginRight: 6 }} />
              Previous Round: {prevRound.round_label || prevRound.title}
            </span>
            <button className="btn ghost sm" onClick={() => setShowPrevRoundDrawer(false)}>
              <X size={13} />
            </button>
          </div>
          <div style={{ padding: 14 }}>
            {!prevRoundDetail ? (
              <span className="muted">Loading previous round feedback…</span>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {prevRoundDetail.feedback_history[0] ? (
                  <div className="history-card" style={{ marginTop: 0 }}>
                    <div className="row-meta" style={{ marginBottom: 6 }}>
                      <span className={`pill ${statusPillClass(prevRoundDetail.feedback_history[0].decision)}`}>
                        {formatStatusLabel(prevRoundDetail.feedback_history[0].decision)}
                      </span>
                      <span>{formatRelativeTime(prevRoundDetail.feedback_history[0].created_at)}</span>
                    </div>
                    {prevRoundDetail.feedback_history[0].answers.map((a, i) => (
                      <div key={i} style={{ marginTop: 5, fontSize: 12 }}>
                        <span className="muted">{i + 1}. {a.question}:</span>{' '}
                        <strong>{a.pow_wow ? 'Pow Wow' : a.answer}</strong>
                        {a.comment && <span className="muted"> — {a.comment}</span>}
                      </div>
                    ))}
                    {prevRoundDetail.feedback_history[0].general_comment && (
                      <div style={{ marginTop: 6 }}>
                        <span className="muted">Note:</span> {prevRoundDetail.feedback_history[0].general_comment}
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="muted" style={{ fontSize: 12 }}>No feedback was recorded on the previous round.</div>
                )}
                {prevRoundDetail.redlines.length > 0 && (
                  <div>
                    <div className="eyebrow" style={{ marginBottom: 6 }}>
                      Previous Round Redlines ({prevRoundDetail.redlines.length})
                    </div>
                    <div className="redline-thumbs">
                      {prevRoundDetail.redlines.map((rl) => (
                        <div className="redline-thumb-card" key={rl.id}>
                          {rl.image_url && (
                            <img src={rl.image_url} alt={rl.media_filename} onClick={() => setPreviewRedline(rl)} />
                          )}
                          <div className="redline-thumb-meta">
                            <span>{rl.media_filename}</span>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Main 2-column workspace */}
      <div className="workspace-grid">
        {/* Left: Media / Auto-Expanded Doc Review / 3D / Audio / Compare / Attachments */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {isDocReviewMode && activeDocAtt ? (
            <div className="panel doc-review-panel">
              <div className="panel-heading">
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <FileText size={15} color="var(--blue)" />
                  <ShareChip
                    show={canShare && shareKeys.has(`media:${activeDocAtt.id}`)}
                    onClick={() => shareToCommunity([`media:${activeDocAtt.id}`], activeDocAtt.caption)}
                  />
                  {docAttachments.length === 1 ? (
                    <span>{activeDocAtt.filename}</span>
                  ) : (
                    <div style={{ display: 'flex', gap: 5 }}>
                      {docAttachments.map((att) => (
                        <button
                          key={att.id}
                          className={`btn sm ${att.id === activeDocAtt.id ? 'primary' : 'ghost'}`}
                          onClick={() => {
                            setActiveDocAttId(att.id)
                            if (!attTexts[att.id]) loadAttachmentText(att)
                          }}
                        >
                          {att.filename}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button
                    className="btn sm"
                    onClick={quoteSelectionToComment}
                    title="Highlight text in the doc and click to quote it into your feedback comment"
                  >
                    <Quote size={12} /> Quote Selection
                  </button>
                  <a className="btn ghost sm" href={activeDocAtt.url} download={activeDocAtt.filename} title="Download">
                    <Download size={13} />
                  </a>
                </div>
              </div>

              {/* Jump TOC bar for long Markdown docs */}
              {docHeadings.length > 2 && (
                <div className="doc-toc">
                  <span className="eyebrow" style={{ marginRight: 4 }}>Jump:</span>
                  {docHeadings.slice(0, 14).map((h) => (
                    <a key={h.id} href={`#${h.id}`} className="doc-toc-link">
                      {h.text}
                    </a>
                  ))}
                </div>
              )}

              {activeDocAtt.caption &&
                activeDocAtt.caption.toLowerCase() !== 'attached file' &&
                activeDocAtt.caption !== activeDocAtt.filename && (
                  <div
                    className="muted"
                    style={{
                      padding: '8px 15px',
                      borderBottom: '1px solid var(--line)',
                      fontSize: 12,
                    }}
                  >
                    {activeDocAtt.caption}
                  </div>
                )}

              <div className="doc-review-body">
                {!activeDocLoaded ? (
                  <span className="muted">Loading document…</span>
                ) : activeDocAtt.kind === 'markdown' ? (
                  <MarkdownView text={activeDocLoaded.text} />
                ) : (
                  <pre className="code-block">{activeDocLoaded.text}</pre>
                )}
              </div>
            </div>
          ) : (
            <div className="panel">
              <div className="panel-heading sticky-panel-heading">
                <span>
                  Media & Visuals{' '}
                  <span className="muted mono" style={{ fontWeight: 400, marginLeft: 6 }}>
                    {media.length} file{media.length === 1 ? '' : 's'}
                  </span>
                </span>
                <div style={{ display: 'flex', gap: 5, alignItems: 'center', flexWrap: 'wrap' }}>
                  {mode === 'grid' && gridEntries.length > 2 && (
                    <div className="seg-group" role="group" aria-label="Grid columns">
                      {([1, 2, 3] as const).map((cols) => (
                        <button
                          key={cols}
                          className={`btn sm ${gridCols === cols ? 'selected' : 'ghost'}`}
                          onClick={() => setGridCols(cols)}
                          title={`${cols} column${cols > 1 ? 's' : ''}`}
                        >
                          <Grid2X2 size={11} /> {cols}x
                        </button>
                      ))}
                    </div>
                  )}
                  {canCompare && (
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
              </div>

              {/* Shared Compare Selector Bar for BOTH Side-by-Side and Wipe */}
              {(mode === 'wipe' || mode === 'side') && canCompare && (
                <div className="wipe-controls" style={{ padding: '10px 14px', borderBottom: '1px solid var(--line)', marginBottom: 0 }}>
                  {thread_rounds.length > 1 && (
                    <select
                      aria-label="Left comparison round"
                      value={leftSourceRoundId}
                      onChange={(e) => {
                        setLeftSourceRoundId(e.target.value)
                        setLeftIdx(0)
                      }}
                      style={{ fontSize: 12 }}
                    >
                      <option value="">Left: This round</option>
                      {thread_rounds
                        .filter((r) => r.id !== review.id)
                        .map((r) => (
                          <option key={r.id} value={r.id}>
                            Left: {r.round_label || r.title}
                          </option>
                        ))}
                    </select>
                  )}
                  <span className="muted" style={{ fontSize: 11.5 }}>Left:</span>
                  <select
                    aria-label="Left image"
                    value={Math.min(leftIdx, Math.max(0, leftPool.length - 1))}
                    onChange={(e) => setLeftIdx(Number(e.target.value))}
                    style={{ fontSize: 12, maxWidth: 220 }}
                  >
                    {leftPool.map((im, i) => (
                      <option key={im.id} value={i}>
                        {im.caption || im.filename}
                      </option>
                    ))}
                  </select>
                  {!leftSourceRoundId && (
                    <button
                      className="btn ghost sm"
                      onClick={() => {
                        const tmp = leftIdx
                        setLeftIdx(rightIdx)
                        setRightIdx(tmp)
                      }}
                      title="Swap left and right images"
                    >
                      <ArrowLeftRight size={13} />
                    </button>
                  )}
                  <span className="muted" style={{ fontSize: 11.5 }}>Right:</span>
                  <select
                    aria-label="Right image"
                    value={Math.min(rightIdx, Math.max(0, imageMedia.length - 1))}
                    onChange={(e) => setRightIdx(Number(e.target.value))}
                    style={{ fontSize: 12, maxWidth: 220 }}
                  >
                    {imageMedia.map((im, i) => (
                      <option key={im.id} value={i}>
                        {im.caption || im.filename}
                      </option>
                    ))}
                  </select>
                </div>
              )}

              {mode === 'wipe' && canCompare ? (
                <div className="wipe-wrap">
                  {!leftImg || !rightImg ? (
                    <p className="muted">Loading comparison images…</p>
                  ) : (
                    <>
                      <div
                        className="wipe-stage"
                        ref={wipeRef}
                        onPointerDown={(e) => {
                          e.currentTarget.setPointerCapture(e.pointerId)
                          setWiping(true)
                          updateWipeFromPointer(e.clientX)
                        }}
                        onPointerMove={(e) => {
                          if (wiping) updateWipeFromPointer(e.clientX)
                        }}
                        onPointerUp={() => setWiping(false)}
                        onPointerCancel={() => setWiping(false)}
                        title="Drag anywhere across the image to compare"
                      >
                        <img src={rightImg.url} alt="Right comparison" draggable={false} />
                        <div className="wipe-overlay" style={{ width: `${wipePos}%` }}>
                          <img
                            src={leftImg.url}
                            alt="Left comparison"
                            draggable={false}
                            style={{ width: wipeWidth }}
                          />
                        </div>
                        <div className="wipe-handle" style={{ left: `${wipePos}%` }}>
                          <ArrowLeftRight size={13} />
                        </div>
                        <span className="wipe-badge left">
                          {leftSourceRoundId ? 'Prev: ' : ''}
                          {leftImg.caption || leftImg.filename}
                        </span>
                        <span className="wipe-badge right">{rightImg.caption || rightImg.filename}</span>
                      </div>
                      <input
                        className="wipe-slider"
                        type="range"
                        min={2}
                        max={98}
                        value={wipePos}
                        onChange={(e) => setWipePos(Number(e.target.value))}
                      />
                    </>
                  )}
                </div>
              ) : mode === 'side' && canCompare ? (
                <div className="media-grid">
                  {[
                    { img: leftImg, label: leftSourceRoundId ? 'Previous Round' : 'Left', isCurrent: !leftSourceRoundId },
                    { img: rightImg, label: 'Right', isCurrent: true },
                  ].map(({ img, label, isCurrent }, idx) =>
                    img ? (
                      <button
                        key={`${label}-${img.id}-${idx}`}
                        className="media-card"
                        onClick={() => {
                          if (!isCurrent) return
                          const vIdx = visualMedia.findIndex((x) => x.id === img.id)
                          if (vIdx >= 0) setStudioState({ index: vIdx })
                        }}
                        title={isCurrent ? 'Click to inspect or annotate' : 'From previous round'}
                      >
                        <img src={img.url} alt={img.caption || img.filename} />
                        <div className="media-caption">
                          <span>
                            <span className="pill" style={{ marginRight: 6 }}>{label}</span>
                            {img.caption || img.filename}
                          </span>
                        </div>
                      </button>
                    ) : (
                      <div key={idx} className="media-card" style={{ padding: 24, textAlign: 'center' }}>
                        <span className="muted">Loading…</span>
                      </div>
                    ),
                  )}
                </div>
              ) : (
                <>
                  {/* Audio players with A/B auto-pause, loop & timestamped notes */}
                  {audioMedia.length > 0 && (
                    <div style={{ padding: 13, display: 'flex', flexDirection: 'column', gap: 10 }}>
                      {audioMedia.map((a) => (
                        <div className="share-float" key={a.id}>
                          <ShareChip
                            show={canShare && shareKeys.has(`media:${a.id}`)}
                            onClick={() => shareToCommunity([`media:${a.id}`], a.caption)}
                          />
                          <AudioPlayerCard
                            reviewId={review.id}
                            media={a}
                            graph={audioGraphs.get(a.id)}
                            canComment={canComment}
                            authorName={auth?.kind === 'share' ? guestName.trim() : undefined}
                            onSaved={(msg) => {
                              onMutated(msg)
                              load(true)
                            }}
                          />
                        </div>
                      ))}
                    </div>
                  )}

                  {visualMedia.length > 0 && (
                    <div
                      className={`media-grid ${
                        gridEntries.length === 1 ? 'single' : gridCols === 1 ? 'single' : gridCols === 3 ? 'cols-3' : ''
                      }`}
                    >
                      {gridEntries.map((entry) => {
                        if (entry.type === 'subject') {
                          const { subject, items } = entry
                          const cover = items[0]
                          const rlTotal = items.reduce((n, it) => n + redlineCountFor(it.id), 0)
                          const clipCount = items.filter((it) => it.kind === 'video').length
                          return (
                            <div key={`subject:${subject}`} className="media-card subject-card">
                              <button
                                className="subject-cover"
                                onClick={() => setStudioState({ index: 0, subject })}
                                title={`Open ${subject} full screen (${items.length} images, ← → to step)`}
                              >
                                {cover.kind === 'video' ? (
                                  <video src={cover.url} loop muted autoPlay playsInline preload="metadata" />
                                ) : (
                                  <img src={cover.url} alt={cover.caption || cover.filename} loading="lazy" />
                                )}
                                <span className="subject-count pill mono">
                                  <Layers size={10} /> {items.length}
                                </span>
                              </button>
                              <div className="subject-strip">
                                {items.map((it, i) => (
                                  <button
                                    key={it.id}
                                    className="subject-thumb"
                                    onClick={() => setStudioState({ index: i, subject })}
                                    title={it.caption || it.filename}
                                  >
                                    {it.thumb_url ? <img src={it.thumb_url} alt="" loading="lazy" /> : <Film size={14} />}
                                  </button>
                                ))}
                              </div>
                              <div className="media-caption">
                                <span>
                                  <strong>{subject}</strong>
                                  <span className="muted">
                                    {' '}· {items.length} {items.length === 1 ? 'image' : 'images'}
                                  </span>
                                </span>
                                <span style={{ display: 'flex', gap: 5, flex: 'none' }}>
                                  {clipCount > 0 && (
                                    <span className="pill blue">
                                      <Film size={10} /> {clipCount}
                                    </span>
                                  )}
                                  {rlTotal > 0 && (
                                    <span className="pill red">
                                      {rlTotal} redline{rlTotal > 1 ? 's' : ''}
                                    </span>
                                  )}
                                </span>
                              </div>
                            </div>
                          )
                        }
                        const { m, idx: idxInVisual } = entry
                        const rlCount = redlineCountFor(m.id)
                        return (
                          <div key={m.id} className="share-float">
                            <ShareChip
                              show={canShare && shareKeys.has(`media:${m.id}`)}
                              onClick={() => shareToCommunity([`media:${m.id}`], m.caption)}
                            />
                            <button
                              type="button"
                              className="media-card"
                              style={{ width: '100%' }}
                              onClick={() => setStudioState({ index: idxInVisual })}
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
                          </div>
                        )
                      })}
                    </div>
                  )}

                  {/* Inline Interactive 3D Models (.glb / .gltf) */}
                  {model3dMedia.length > 0 && (
                    <div style={{ padding: 13, display: 'flex', flexDirection: 'column', gap: 12 }}>
                      {model3dMedia.map((m) => (
                        <div className="share-float" key={m.id}>
                        <ShareChip
                          show={canShare && shareKeys.has(`media:${m.id}`)}
                          onClick={() => shareToCommunity([`media:${m.id}`], m.caption)}
                        />
                        <ModelViewerCard
                          media={m}
                          onCaptureRedline={(dataUrl, med) =>
                            setStudioState({
                              index: 0,
                              capturedFrame: {
                                dataUrl,
                                time: null,
                                w: 1280,
                                h: 720,
                                kind: 'model3d_redline',
                                mediaId: med.id,
                                mediaFilename: med.filename,
                              },
                            })
                          }
                        />
                        </div>
                      ))}
                    </div>
                  )}

                  {otherMedia.length > 0 && (
                    <div style={{ padding: 13, display: 'flex', flexDirection: 'column', gap: 8 }}>
                      {otherMedia.map((m) => {
                        const canPreview = m.kind === 'markdown' || m.kind === 'code'
                        const isOpen = openAttId === m.id
                        const loaded = attTexts[m.id]
                        return (
                          <div className="audio-card" key={m.id} style={{ padding: 0, overflow: 'hidden' }}>
                            <div
                              style={{
                                display: 'flex',
                                alignItems: 'center',
                                gap: 10,
                                padding: '10px 12px',
                                cursor: canPreview ? 'pointer' : 'default',
                              }}
                              onClick={() => canPreview && toggleAttachment(m)}
                            >
                              {m.kind === 'markdown' ? (
                                <FileText size={16} color="var(--blue)" />
                              ) : m.kind === 'code' ? (
                                <Code2 size={16} color="var(--blue)" />
                              ) : (
                                <Box size={16} color="var(--blue)" />
                              )}
                              <div style={{ minWidth: 0 }}>
                                <strong>{m.caption || m.filename}</strong>
                                <div className="muted mono" style={{ fontSize: 11 }}>{m.filename} · {m.kind}</div>
                              </div>
                              <span style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8, flex: 'none' }}>
                                {canPreview && (
                                  <span className="muted" style={{ fontSize: 11 }}>{isOpen ? 'Hide' : 'Preview'}</span>
                                )}
                                <ShareChip
                                  show={canShare && shareKeys.has(`media:${m.id}`)}
                                  onClick={() => shareToCommunity([`media:${m.id}`], m.caption)}
                                />
                                <a
                                  className="btn sm"
                                  style={{ textDecoration: 'none' }}
                                  href={m.url}
                                  download={m.filename}
                                  onClick={(e) => e.stopPropagation()}
                                >
                                  <Download size={12} /> Download
                                </a>
                              </span>
                            </div>
                            {canPreview && isOpen && (
                              <div className="attachment-preview">
                                {!loaded ? (
                                  <span className="muted">Loading preview…</span>
                                ) : m.kind === 'markdown' ? (
                                  <MarkdownView text={loaded.text} />
                                ) : (
                                  <pre className="code-block">{loaded.text}</pre>
                                )}
                              </div>
                            )}
                          </div>
                        )
                      })}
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
                        <div
                          className="attachment-row"
                          style={{ cursor: canPreview ? 'pointer' : 'default' }}
                          onClick={() => canPreview && toggleAttachment(att)}
                        >
                          {att.kind === 'markdown' ? (
                            <FileText size={15} color="var(--blue)" />
                          ) : att.kind === 'audio' ? (
                            <Music size={15} color="var(--orange)" />
                          ) : (
                            <Code2 size={15} className="muted" />
                          )}
                          <span style={{ flex: 1 }}>
                            <strong style={{ fontSize: 12.5 }}>{att.filename}</strong>
                            {att.caption && att.caption !== 'Attached file' && att.caption !== 'attached file' && (
                              <span className="muted"> — {att.caption}</span>
                            )}
                          </span>
                          {canPreview && (
                            <span className="muted" style={{ fontSize: 11 }}>{isOpen ? 'Hide' : 'Preview'}</span>
                          )}
                          <ShareChip
                            show={canShare && shareKeys.has(`media:${att.id}`)}
                            onClick={() => shareToCommunity([`media:${att.id}`], att.caption)}
                          />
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
                              <AudioPlayerCard
                                reviewId={review.id}
                                media={att}
                                canComment={canComment}
                                authorName={auth?.kind === 'share' ? guestName.trim() : undefined}
                                onSaved={(msg) => {
                                  onMutated(msg)
                                  load(true)
                                }}
                              />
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
          )}

          {/* Saved Redlines, Video & Audio Notes gallery */}
          {redlines.length > 0 && (
            <div className="panel">
              <div className="panel-heading">
                <span>Saved Redlines & Notes ({redlines.length})</span>
              </div>
              <div style={{ padding: 13 }}>
                <div className="redline-thumbs">
                  {redlines.map((rl) => (
                    <div className="redline-thumb-card" key={rl.id}>
                      {rl.image_url ? (
                        <img
                          src={`${rl.image_url}?t=${encodeURIComponent(rl.created_at)}&v=${redlineRev}`}
                          alt={rl.media_filename}
                          onClick={() => setPreviewRedline(rl)}
                        />
                      ) : (
                        <div style={{ padding: 12, fontSize: 12 }}>
                          <div className="eyebrow" style={{ marginBottom: 6 }}>
                            {rl.kind === 'audio_comments' ? 'Audio Notes' : 'Video Comments'} · {rl.media_filename}
                          </div>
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
                          {rl.advisory && (
                            <span className="pill amber" style={{ marginRight: 5, padding: '0 5px' }}>
                              {rl.author_name || 'Friend'}
                            </span>
                          )}
                          {rl.media_filename} ·{' '}
                          {rl.collected_at
                            ? 'Picked up'
                            : rl.advisory && !rl.forwarded_at
                              ? 'Advisory'
                              : 'Waiting for agent'}
                        </span>
                        <div style={{ display: 'flex', gap: 3, alignItems: 'center' }}>
                          <ShareChip
                            show={canShare && shareKeys.has(`redline:${rl.id}`)}
                            onClick={() => shareToCommunity([`redline:${rl.id}`], rl.overall_comment)}
                          />
                          {isOwner && rl.advisory && !rl.forwarded_at && (
                            <button
                              type="button"
                              className="btn primary sm"
                              onClick={async () => {
                                setSubmitError('')
                                try {
                                  await api.forwardRedline(review.id, rl.id)
                                  onMutated(`Sent ${rl.author_name || 'friend'}'s redline to agent inbox`)
                                  load(true)
                                } catch (ex) {
                                  setSubmitError(errorMessage(ex, 'Could not forward redline.'))
                                }
                              }}
                              title="Forward this friend's redline to your AI agents"
                            >
                              <Send size={11} /> Send to Agent
                            </button>
                          )}
                          {canEditRedline(rl) && (
                              <button
                                type="button"
                                className="btn ghost sm"
                                onClick={() => {
                                  const mIdx = Math.max(0, visualMedia.findIndex((m) => m.id === rl.media_id))
                                  setStudioState({ index: mIdx, editingRedline: rl })
                                }}
                                title="Edit redline"
                              >
                                <Edit3 size={12} />
                              </button>
                            )}
                          {canDeleteRedline(rl) && (
                            <button type="button" className="btn ghost sm" onClick={() => handleDeleteRedline(rl.id)} title="Delete">
                              <Trash2 size={12} />
                            </button>
                          )}
                        </div>
                      </div>
                      <div style={{ padding: '0 8px 6px' }}>
                        <ReplyThread
                          targetType="redline"
                          targetId={rl.id}
                          replies={rl.replies ?? []}
                          canReply={canReply}
                          {...replyProps}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* Linked Tickets & Friend Ideas filed from this review */}
          {(isOwner || canComment) && (tickets.length > 0 || onCreateTicket) && (
            <div className="panel">
              <div className="panel-heading">
                <span>
                  <Ticket size={14} style={{ verticalAlign: -2, marginRight: 6 }} />
                  {isOwner ? `Linked Tickets (${tickets.length})` : `Your Ideas on This Review (${tickets.length})`}
                </span>
                {onCreateTicket && (
                  <button className="btn ghost sm" onClick={() => onCreateTicket()}>
                    <Plus size={12} /> {isOwner ? 'File Ticket' : 'Suggest Idea'}
                  </button>
                )}
              </div>
              {tickets.length === 0 ? (
                <div style={{ padding: '12px 15px', fontSize: 12 }} className="muted">
                  {isOwner ? 'No tickets linked to this review yet.' : 'No ideas submitted on this review yet.'}
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column' }}>
                  {tickets.map((t) => (
                    <div className="queue-row" key={t.id} style={{ padding: '10px 15px' }}>
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div className="row-title" style={{ fontSize: 12.5 }}>
                          <span className="mono muted" style={{ marginRight: 6 }}>{t.id}</span>
                          {t.title}
                        </div>
                        <div className="row-meta">
                          {t.advisory && t.author_name && (
                            <span className="pill amber">From {t.author_name}</span>
                          )}
                          <span className="pill">{t.type}</span>
                          <span className={`pill ${t.priority === 'now' ? 'red' : ''}`}>{t.priority}</span>
                          <span className={`pill ${statusPillClass(t.status)}`}>
                            {t.advisory && !t.forwarded_at ? 'friend triage' : t.status}
                          </span>
                          {t.media_filename && <span className="mono">{t.media_filename}</span>}
                          {t.filed_as && <span className="mono">→ {t.filed_as}</span>}
                        </div>
                        {/* Ideas are listed only to their author and the game's owner, who can both reply. */}
                        <ReplyThread
                          targetType="ticket"
                          targetId={t.id}
                          replies={t.replies ?? []}
                          canReply={auth?.kind !== 'share'}
                          {...replyProps}
                        />
                      </div>
                      {isOwner && t.advisory && !t.forwarded_at && (
                        <button
                          type="button"
                          className="btn sm primary"
                          onClick={async () => {
                            setSubmitError('')
                            try {
                              await api.forwardTicket(t.id)
                              onMutated('Idea sent to AI agent inbox')
                              load(true)
                            } catch (ex) {
                              setSubmitError(errorMessage(ex, 'Could not forward idea.'))
                            }
                          }}
                          title="Approve and send this friend's idea to your AI agents"
                        >
                          Send to Agent
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Right: Sticky Agent Note, Questions Form & Feedback History */}
        <div className="panel feedback">
          <div className="panel-heading">
            <span>Brief & Feedback</span>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              {redlines.length > 0 && (
                <span className="pill red">{redlines.length} redline{redlines.length === 1 ? '' : 's'}</span>
              )}
              <MessageSquare size={14} className="muted" />
            </div>
          </div>
          <div className="feedback-scroll">
            <div className="eyebrow">Agent Note {review.agent ? `· ${review.agent}` : ''}</div>
            <div className="feedback-note">
              {review.note ? <MarkdownView text={review.note} /> : <span className="muted">No note provided.</span>}
            </div>

            {restoredDraft && editing && (
              <div className="draft-banner">
                <span>Restored unsaved draft</span>
                <button
                  className="btn ghost sm"
                  onClick={() => {
                    clearStoredDraft(review.id)
                    setRestoredDraft(false)
                    setHasUnsavedDraft(false)
                    load(false)
                  }}
                >
                  Discard draft
                </button>
              </div>
            )}

            {/* Latest official summary banner (Owner) */}
            {isOwner && latestFb && !editing && (
              <div className="history-card" style={{ borderColor: '#2f5543', background: '#19231f', marginTop: 14 }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                  <span className={`pill ${statusPillClass(latestFb.decision)}`}>
                    <Check size={11} /> {formatStatusLabel(latestFb.decision)}
                  </span>
                  <span className="muted mono" style={{ fontSize: 10.5 }}>
                    {latestFb.collected_at ? `Picked up by ${latestFb.collected_by || 'agent'}` : 'Waiting for agent'} ·{' '}
                    {formatRelativeTime(latestFb.created_at)}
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
                    <div style={{ whiteSpace: 'pre-wrap' }}>{latestFb.general_comment}</div>
                  </div>
                )}
                <button className="btn sm" style={{ marginTop: 10 }} onClick={() => setEditing(true)}>
                  Edit Answers
                </button>
              </div>
            )}

            {/* Advisory Friend & Guest Feedback cards (visible to Owner + friends; Owner can click Send to Agent) */}
            {advisoryFeedback.length > 0 && (
              <div style={{ marginTop: 14 }}>
                <div className="eyebrow" style={{ marginBottom: 6, display: 'flex', alignItems: 'center', gap: 6 }}>
                  <Users size={12} color="var(--amber)" /> Friend &amp; Guest Feedback ({advisoryFeedback.length})
                </div>
                {advisoryFeedback.map((fb) => (
                  <div className="history-card" key={fb.id} style={{ borderColor: '#554629', background: '#211d16' }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                      <span className="pill amber">
                        {fb.author_role === 'guest' ? 'Guest' : 'Friend'} · {fb.author_name || 'Guest'}
                      </span>
                      <span className="muted mono" style={{ fontSize: 10.5 }}>
                        {fb.collected_at
                          ? `Picked up by ${fb.collected_by || 'agent'}`
                          : fb.forwarded_at
                            ? 'Sent to agent ✓'
                            : 'Advisory only'}{' '}
                        · {formatRelativeTime(fb.created_at)}
                      </span>
                    </div>
                    {fb.answers
                      .filter((a) => a.answer || a.comment)
                      .map((a, i) => (
                        <div key={i} style={{ marginTop: 7, paddingTop: 6, borderTop: '1px solid var(--line-soft)' }}>
                          <div className="muted" style={{ fontSize: 11 }}>{a.question}</div>
                          {a.answer && <div style={{ fontWeight: 600, marginTop: 2 }}>{a.answer}</div>}
                          {a.comment && <div className="muted" style={{ fontSize: 11.5, marginTop: 2 }}>{a.comment}</div>}
                        </div>
                      ))}
                    {fb.general_comment && (
                      <div style={{ marginTop: 7, paddingTop: 6, borderTop: '1px solid var(--line-soft)', whiteSpace: 'pre-wrap' }}>
                        {fb.general_comment}
                      </div>
                    )}
                    {isOwner && !fb.forwarded_at && (
                      <button
                        type="button"
                        className="btn primary sm"
                        style={{ marginTop: 9 }}
                        onClick={async () => {
                          setSubmitError('')
                          try {
                            await api.forwardFeedback(review.id, fb.id)
                            onMutated(`Sent ${fb.author_name || 'friend'}'s feedback to agent inbox`)
                            load(true)
                          } catch (ex) {
                            setSubmitError(errorMessage(ex, 'Could not forward feedback.'))
                          }
                        }}
                      >
                        <Send size={11} /> Send to Agent
                      </button>
                    )}
                    <ReplyThread
                      targetType="feedback"
                      targetId={fb.id}
                      replies={fb.replies ?? []}
                      canReply={canReply}
                      {...replyProps}
                    />
                  </div>
                ))}
              </div>
            )}

            {/* Read-only notice for Viewer role */}
            {!canComment && (
              <div className="history-card" style={{ marginTop: 14 }}>
                <div style={{ fontWeight: 600, marginBottom: 4 }}>Read-only showcase</div>
                <p className="muted" style={{ fontSize: 12 }}>
                  You can inspect all media, zoom/pan, wipe-compare, scrub clips, and orbit 3D models. Commenting and redlining are disabled for this link.
                </p>
              </div>
            )}

            {/* Advisory banner + Guest Name input for Friends / Share Commenters */}
            {!isOwner && canComment && (
              <div className="history-card" style={{ borderColor: '#554629', background: '#211d16', marginTop: 14 }}>
                <div style={{ fontSize: 12, color: '#e8be63', fontWeight: 600 }}>Advisory Feedback Mode</div>
                <p className="muted" style={{ fontSize: 11.5, marginTop: 3 }}>
                  Your notes and redlines are shared with the creator under your name and won't directly trigger AI agents.
                </p>
                {auth?.kind === 'share' && (
                  <input
                    type="text"
                    placeholder="Your name (e.g. Alex)…"
                    value={guestName}
                    onChange={(e) => setGuestName(e.target.value)}
                    style={{ width: '100%', padding: '7px 9px', marginTop: 8, fontSize: 12 }}
                  />
                )}
              </div>
            )}

            {/* Editable Questions Form */}
            {canComment && (editing || !isOwner) && (
              <>
                {review.questions.length > 0 && (
                  <div style={{ marginTop: 18, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                    <div style={{ fontWeight: 650, fontSize: 13 }}>
                      Questions <span className="muted mono">({review.questions.length})</span>
                    </div>
                    <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                      {hasAnyProposal && (
                        <button className="btn ghost sm" onClick={acceptAllProposals} title="Select the agent's proposal on every question">
                          <Sparkles size={11} /> Accept Proposals
                        </button>
                      )}
                      <span className="muted mono" style={{ fontSize: 10 }} title="Keyboard: J/K switch question, 1-5 pick option, P Pow Wow">
                        J/K · 1-5 · P
                      </span>
                    </div>
                  </div>
                )}

                {review.questions.map((q, i) => {
                  const d = drafts[i] || { choice: '', other: '', comment: '', powWow: false }
                  const isFocused = i === activeQIdx
                  return (
                    <div
                      className={`question-card ${d.powWow ? 'pow' : ''} ${isFocused && review.questions.length > 1 ? 'focused-q' : ''}`}
                      key={i}
                      onClick={() => setActiveQIdx(i)}
                    >
                      <h3>
                        <span className="muted mono">{String(i + 1).padStart(2, '0')} </span>
                        {q.q}
                      </h3>
                      <div style={{ opacity: d.powWow ? 0.38 : 1, pointerEvents: d.powWow ? 'none' : 'auto' }}>
                        {q.options.map((opt, j) => (
                          <label className="option" key={j}>
                            <input
                              type="radio"
                              name={`q-${review.id}-${i}`}
                              checked={d.choice === opt}
                              onChange={() => updateQuestionDraft(i, { choice: opt })}
                            />
                            <span>
                              {isFocused && j < 5 && <kbd style={{ marginRight: 5 }}>{j + 1}</kbd>}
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
                                onChange={() => updateQuestionDraft(i, { choice: '__other' })}
                              />
                              <span>Other</span>
                            </label>
                            {d.choice === '__other' && (
                              <input
                                type="text"
                                placeholder="Type your answer..."
                                value={d.other}
                                onChange={(e) => updateQuestionDraft(i, { choice: '__other', other: e.target.value })}
                              />
                            )}
                          </>
                        ) : (
                          <input
                            type="text"
                            placeholder="Your answer..."
                            value={d.other}
                            onChange={(e) => updateQuestionDraft(i, { choice: '__other', other: e.target.value })}
                          />
                        )}
                      </div>

                      <input
                        type="text"
                        placeholder="Optional comment on this question..."
                        value={d.comment}
                        onChange={(e) => updateQuestionDraft(i, { comment: e.target.value })}
                      />

                      {isOwner && (
                        <label className="pow-toggle">
                          <input
                            type="checkbox"
                            checked={d.powWow}
                            onChange={(e) => updateQuestionDraft(i, { powWow: e.target.checked })}
                          />
                          Pow Wow — talk this one through in chat instead
                        </label>
                      )}
                    </div>
                  )
                })}

                <div style={{ marginTop: 14 }}>
                  <div className="eyebrow" style={{ marginBottom: 4 }}>Anything else (optional)</div>
                  <textarea
                    rows={3}
                    value={generalComment}
                    onChange={(e) => {
                      setHasUnsavedDraft(true)
                      setGeneralComment(e.target.value)
                    }}
                    placeholder="Overall notes, tweaks, or follow-up direction for the agent..."
                  />
                </div>
              </>
            )}

            {submitError && (
              <div style={{ marginTop: 10, padding: '8px 10px', borderRadius: 6, background: '#4a2626', color: '#f6a09a', fontSize: 12 }}>
                Failed to save: {submitError}
              </div>
            )}

            {/* Prior official feedback log (Owner only, if more than 1 entry) */}
            {isOwner && officialFeedback.length > 1 && (
              <details style={{ marginTop: 14 }}>
                <summary className="muted" style={{ cursor: 'pointer', fontSize: 11.5 }}>
                  Previous submissions ({officialFeedback.length - 1})
                </summary>
                {officialFeedback.slice(1).map((fb) => (
                  <div className="history-card" key={fb.id}>
                    <div className="row-meta">
                      <span className="pill">{formatStatusLabel(fb.decision)}</span>
                      <span className="mono">{formatRelativeTime(fb.created_at)}</span>
                      <span>
                        {fb.collected_by === 'superseded'
                          ? 'Superseded'
                          : fb.collected_at
                            ? `Picked up by ${fb.collected_by || 'agent'}`
                            : 'Superseded'}
                      </span>
                    </div>
                    {fb.general_comment && <p style={{ marginTop: 5 }}>{fb.general_comment}</p>}
                  </div>
                ))}
              </details>
            )}
          </div>

          {canComment && (editing || !isOwner) && (
            <div className="feedback-footer">
              {!isOwner ? (
                <button className="btn primary" disabled={submitting} onClick={() => submit('answered', false)}>
                  <Send size={13} /> {submitting ? 'Sending…' : 'Send Advisory Feedback'}
                </button>
              ) : review.questions.length > 0 ? (
                <>
                  <button className="btn success" disabled={submitting} onClick={() => submit('approved', triage)} title="Submit answers and mark review Approved">
                    <Check size={14} /> {triage ? 'Approve & Next' : 'Approve'}
                  </button>
                  <button className="btn primary" disabled={submitting} onClick={() => submit('answered', triage)} title="Submit answers (⌘↵)">
                    {submitting ? 'Saving…' : triage ? 'Submit & Next →' : 'Submit'}
                  </button>
                  <button className="btn danger" disabled={submitting} onClick={() => submit('changes_requested', triage)}>
                    Changes
                  </button>
                </>
              ) : (
                <>
                  <button className="btn success" disabled={submitting} onClick={() => submit('approved', triage)}>
                    <Check size={14} /> {triage ? 'Looks Good & Next' : 'Looks Good'}
                  </button>
                  <button className="btn danger" disabled={submitting} onClick={() => submit('changes_requested', triage)}>
                    Changes Needed
                  </button>
                </>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Full-screen Redline & Video Studio */}
      {studioState !== null && (studioMedia.length > 0 || studioState.capturedFrame || studioState.editingRedline) && (
        <RedlineStudio
          reviewId={review.id}
          key={studioSubject ?? ''}
          mediaList={studioMedia}
          initialIndex={studioState.index}
          existingRedlines={redlines}
          editingRedline={studioState.editingRedline || null}
          initialCapturedFrame={studioState.capturedFrame || null}
          readOnly={!canComment}
          guestName={auth?.kind === 'share' ? guestName.trim() : ''}
          onClose={() => setStudioState(null)}
          onShare={
            canShare
              ? (key, caption) => {
                  if (shareKeys.has(key)) shareToCommunity([key], caption)
                }
              : undefined
          }
          onSaved={(msg) => {
            onMutated(msg)
            load(true)
          }}
          onCreateTicket={
            (isOwner || canComment) && onCreateTicket
              ? (mediaFilename, ts) =>
                  onCreateTicket({
                    mediaFilename,
                    detailsPrefix:
                      ts !== null && ts !== undefined
                        ? `Timestamp: ${Math.floor(ts / 60)}:${(ts % 60).toFixed(1).padStart(4, '0')}\n`
                        : '',
                  })
              : undefined
          }
        />
      )}

      {/* Share Modal (Owner only) */}
      {canManage && (
        <ShareModal
          open={shareOpen}
          projectSlug={review.project_slug}
          reviewId={review.id}
          reviewTitle={review.title}
          threadKey={review.thread_key}
          onClose={() => setShareOpen(false)}
          onChanged={(msg) => onMutated(msg)}
        />
      )}

      {/* Full-size saved redline viewer */}
      {previewRedline && (
        <div className="modal-backdrop" onClick={() => setPreviewRedline(null)} role="dialog" aria-modal="true" aria-label="Saved redline preview">
          <div className="studio" style={{ height: 'auto', maxHeight: '92vh' }} onClick={(e) => e.stopPropagation()}>
            <div className="studio-bar">
              <strong>Saved Redline: {previewRedline.media_filename}</strong>
              <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
                {canEditRedline(previewRedline) && (
                  <button
                    type="button"
                    className="btn sm"
                    onClick={() => {
                      const rl = previewRedline
                      setPreviewRedline(null)
                      const mIdx = Math.max(0, visualMedia.findIndex((m) => m.id === rl.media_id))
                      setStudioState({ index: mIdx, editingRedline: rl })
                    }}
                  >
                    <Edit3 size={12} /> Edit
                  </button>
                )}
                <button type="button" className="btn ghost sm" onClick={() => setPreviewRedline(null)} aria-label="Close">
                  <X size={15} />
                </button>
              </div>
            </div>
            <div style={{ overflow: 'auto', padding: 14, textAlign: 'center', background: '#141517' }}>
              <img
                src={`${previewRedline.image_url}?t=${encodeURIComponent(previewRedline.created_at)}&v=${redlineRev}`}
                alt={previewRedline.media_filename}
                style={{ maxWidth: '100%', maxHeight: '78vh' }}
              />
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

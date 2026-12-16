import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Camera,
  Check,
  ChevronLeft,
  ChevronRight,
  Circle,
  Eye,
  EyeOff,
  Film,
  Highlighter,
  MapPin,
  MousePointer,
  MoveUpRight,
  Pause,
  Pen,
  Play,
  Plus,
  Users,
  Redo2,
  Repeat,
  RotateCcw,
  Save,
  SkipBack,
  SkipForward,
  Square,
  Trash2,
  Type,
  Undo2,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import type { MediaItem, RedlineEntry, VectorMark } from '../types'
import { api } from '../api'
import { errorMessage } from '../utils'

type ToolId = 'inspect' | 'pen' | 'highlight' | 'arrow' | 'box' | 'circle' | 'text' | 'pin'
type StrokeSize = 'sm' | 'md' | 'lg'

const COLORS = [
  { hex: '#e5534b', label: 'Red (Fix)' },
  { hex: '#4cc38a', label: 'Green (Keep)' },
  { hex: '#60a5fa', label: 'Blue (Note)' },
  { hex: '#f5c542', label: 'Yellow (Highlight)' },
] as const

interface VideoComment {
  t: number
  s: string
}

export interface CapturedFrameInput {
  dataUrl: string
  time: number | null
  w: number
  h: number
  kind: 'video_frame_redline' | 'model3d_redline'
  mediaId?: number | null
  mediaFilename?: string
}

interface RedlineStudioProps {
  reviewId: string
  mediaList: MediaItem[]
  initialIndex: number
  existingRedlines?: RedlineEntry[]
  editingRedline?: RedlineEntry | null
  initialCapturedFrame?: CapturedFrameInput | null
  readOnly?: boolean
  guestName?: string
  onClose: () => void
  onSaved: (message: string) => void
  onCreateTicket?: (mediaFilename: string, timestampSec?: number | null) => void
  /** Share an item to the Community Hub; key is media:<id> or redline:<id>. */
  onShare?: (key: string, caption: string) => void
}

function fmtTime(sec: number): string {
  const tenths = Math.round(Math.max(0, sec || 0) * 10)
  const m = Math.floor(tenths / 600)
  const s = (tenths % 600) / 10
  return `${m}:${s < 10 ? '0' : ''}${s.toFixed(1)}`
}

function drawMarksOnCanvas(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  marks: VectorMark[],
  alpha = 1,
  hoveredPinIdx: number | null = null,
) {
  const baseStroke = Math.max(3, Math.round(w / 260))
  const fontSz = Math.max(16, Math.round(w / 52))
  const pinR = Math.max(14, Math.round(w / 72))
  let pinCount = 0

  for (let idx = 0; idx < marks.length; idx++) {
    const m = marks[idx]
    const pts = (m.points || []).map((p) => ({ x: p.x * w, y: p.y * h }))
    if (!pts.length) continue
    const sizeMult = m.stroke_width === 'sm' ? 0.65 : m.stroke_width === 'lg' ? 1.65 : 1.0
    const strokeW = Math.max(2, Math.round(baseStroke * sizeMult))
    const color = m.color || (m.tool === 'highlight' ? '#f5c542' : m.tool === 'pin' ? '#e95420' : '#e5534b')

    ctx.save()
    ctx.globalAlpha = alpha
    ctx.lineCap = 'round'
    ctx.lineJoin = 'round'

    if (m.tool === 'pen') {
      ctx.strokeStyle = color
      ctx.lineWidth = strokeW
      ctx.beginPath()
      pts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)))
      ctx.stroke()
    } else if (m.tool === 'highlight') {
      ctx.globalAlpha = alpha * 0.45
      ctx.strokeStyle = color
      ctx.lineWidth = strokeW * 4
      ctx.beginPath()
      pts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)))
      ctx.stroke()
    } else if (m.tool === 'box' && pts.length >= 2) {
      const a = pts[0]
      const b = pts[pts.length - 1]
      ctx.strokeStyle = color
      ctx.lineWidth = strokeW
      ctx.strokeRect(Math.min(a.x, b.x), Math.min(a.y, b.y), Math.abs(b.x - a.x), Math.abs(b.y - a.y))
    } else if (m.tool === 'circle' && pts.length >= 2) {
      const a = pts[0]
      const b = pts[pts.length - 1]
      const cx = (a.x + b.x) / 2
      const cy = (a.y + b.y) / 2
      const rx = Math.abs(b.x - a.x) / 2
      const ry = Math.abs(b.y - a.y) / 2
      ctx.strokeStyle = color
      ctx.lineWidth = strokeW
      ctx.beginPath()
      ctx.ellipse(cx, cy, Math.max(1, rx), Math.max(1, ry), 0, 0, Math.PI * 2)
      ctx.stroke()
    } else if (m.tool === 'arrow' && pts.length >= 2) {
      const a = pts[0]
      const b = pts[pts.length - 1]
      ctx.strokeStyle = color
      ctx.fillStyle = color
      ctx.lineWidth = strokeW
      ctx.beginPath()
      ctx.moveTo(a.x, a.y)
      ctx.lineTo(b.x, b.y)
      ctx.stroke()
      const angle = Math.atan2(b.y - a.y, b.x - a.x)
      const head = Math.max(18, strokeW * 5)
      ctx.beginPath()
      ctx.moveTo(b.x, b.y)
      ctx.lineTo(b.x - head * Math.cos(angle - 0.45), b.y - head * Math.sin(angle - 0.45))
      ctx.lineTo(b.x - head * Math.cos(angle + 0.45), b.y - head * Math.sin(angle + 0.45))
      ctx.closePath()
      ctx.fill()
    } else if (m.tool === 'text' && m.text) {
      ctx.font = `700 ${fontSz}px system-ui, sans-serif`
      ctx.textBaseline = 'top'
      const tw = ctx.measureText(m.text).width
      const pad = Math.max(6, Math.round(fontSz * 0.28))
      const boxH = fontSz * 1.15 + pad * 2
      ctx.fillStyle = 'rgba(255,255,255,0.95)'
      ctx.fillRect(pts[0].x, pts[0].y, tw + pad * 2, boxH)
      ctx.strokeStyle = color
      ctx.lineWidth = Math.max(2, Math.round(strokeW / 2))
      ctx.strokeRect(pts[0].x, pts[0].y, tw + pad * 2, boxH)
      ctx.fillStyle = color === '#f5c542' ? '#1a1c20' : color
      ctx.fillText(m.text, pts[0].x + pad, pts[0].y + pad)
    } else if (m.tool === 'pin') {
      pinCount += 1
      const p = pts[0]
      const isHovered = hoveredPinIdx === idx
      if (isHovered) {
        ctx.beginPath()
        ctx.arc(p.x, p.y, pinR * 1.55, 0, Math.PI * 2)
        ctx.fillStyle = 'rgba(233, 84, 32, 0.32)'
        ctx.fill()
      }
      ctx.beginPath()
      ctx.arc(p.x, p.y, isHovered ? pinR * 1.15 : pinR, 0, Math.PI * 2)
      ctx.fillStyle = color
      ctx.fill()
      ctx.lineWidth = Math.max(2, Math.round(baseStroke / 2))
      ctx.strokeStyle = '#ffffff'
      ctx.stroke()
      ctx.fillStyle = color === '#f5c542' ? '#141619' : '#ffffff'
      ctx.font = `700 ${Math.round(pinR * 1.05)}px system-ui, sans-serif`
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillText(String(pinCount), p.x, p.y + 1)
    }
    ctx.restore()
  }
}

export function RedlineStudio({
  reviewId,
  mediaList,
  initialIndex,
  existingRedlines = [],
  editingRedline = null,
  initialCapturedFrame = null,
  readOnly = false,
  guestName = '',
  onClose,
  onSaved,
  onCreateTicket,
  onShare,
}: RedlineStudioProps) {
  const [index, setIndex] = useState(() =>
    mediaList.length > 0 ? Math.max(0, Math.min(initialIndex, mediaList.length - 1)) : 0,
  )
  const item = mediaList[index]
  const isVideo = item?.kind === 'video'

  // Editing existing redline ID (null = creating new redline)
  const [activeEditId, setActiveEditId] = useState<number | null>(editingRedline?.id ?? null)

  // Drawing state (atomic history avoids StrictMode double-undo and makes drags undoable)
  const [tool, setTool] = useState<ToolId>(readOnly ? 'inspect' : 'pen')
  const [color, setColor] = useState<string>('#e5534b')
  const [strokeSize, setStrokeSize] = useState<StrokeSize>('md')
  const [history, setHistory] = useState<{
    past: VectorMark[][]
    present: VectorMark[]
    future: VectorMark[][]
  }>(() => ({
    past: [],
    present:
      editingRedline && editingRedline.kind !== 'video_comments' && editingRedline.kind !== 'audio_comments'
        ? (editingRedline.annotations as VectorMark[])
        : [],
    future: [],
  }))
  const marks = history.present
  const canUndo = history.past.length > 0
  const canRedo = history.future.length > 0

  const [drawing, setDrawing] = useState(false)
  const [draggingPinIdx, setDraggingPinIdx] = useState<number | null>(null)
  const [hoveredPinIdx, setHoveredPinIdx] = useState<number | null>(null)
  const [spaceDown, setSpaceDown] = useState(false)
  const [showSavedOverlay, setShowSavedOverlay] = useState(true)

  const [backdrop, setBackdrop] = useState<'dark' | 'gray' | 'light'>('dark')
  // Atomic zoom + pan prevents StrictMode double-pan inside zoomAtPoint
  const [view, setView] = useState({ zoom: 1, pan: { x: 0, y: 0 } })
  const zoom = view.zoom
  const pan = view.pan
  const swipeStart = useRef<{ x: number; y: number } | null>(null)
  const [panning, setPanning] = useState<{ sx: number; sy: number; ox: number; oy: number } | null>(null)
  const [overallComment, setOverallComment] = useState(editingRedline?.overall_comment || '')
  const [pendingText, setPendingText] = useState<{ x: number; y: number; value: string } | null>(null)
  const textCommittedRef = useRef(false)
  const [saving, setSaving] = useState(false)
  const [savedBanner, setSavedBanner] = useState('')
  const [saveError, setSaveError] = useState('')

  // Video state (kept separate from frame-redline comment so annotating a frame never wipes video comments!)
  const videoRef = useRef<HTMLVideoElement>(null)
  const [rate, setRate] = useState(1)
  const [fps, setFps] = useState<24 | 30 | 60>(30)
  const [paused, setPaused] = useState(true)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(0)
  const [loopA, setLoopA] = useState<number | null>(null)
  const [loopB, setLoopB] = useState<number | null>(null)
  const [videoComments, setVideoComments] = useState<VideoComment[]>(() =>
    editingRedline && editingRedline.kind === 'video_comments'
      ? editingRedline.annotations
          .filter((a) => a.s || a.text)
          .map((a) => ({ t: a.t ?? 0, s: a.s || a.text || '' }))
      : [],
  )
  const [videoOverallComment, setVideoOverallComment] = useState(
    editingRedline && editingRedline.kind === 'video_comments' ? editingRedline.overall_comment || '' : '',
  )
  const [commentInput, setCommentInput] = useState('')

  // Captured frame (from paused video, 3D snapshot, or editing an existing video_frame_redline/model3d_redline)
  const [capturedFrame, setCapturedFrame] = useState<CapturedFrameInput | null>(() => {
    if (initialCapturedFrame) return initialCapturedFrame
    if (
      editingRedline &&
      (editingRedline.kind === 'video_frame_redline' || editingRedline.kind === 'model3d_redline') &&
      (editingRedline.base_frame_url || editingRedline.image_url)
    ) {
      return {
        dataUrl: editingRedline.base_frame_url || editingRedline.image_url,
        time: editingRedline.timestamp_sec,
        w: 1280,
        h: 720,
        kind: editingRedline.kind,
        mediaId: editingRedline.media_id,
        mediaFilename: editingRedline.media_filename,
      }
    }
    return null
  })

  const stageRef = useRef<HTMLDivElement>(null)
  const imgRef = useRef<HTMLImageElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [canvasSize, setCanvasSize] = useState({ w: 1200, h: 800 })

  const activeCanvasMode = !isVideo || capturedFrame !== null
  const isCanvasDirty = marks.length > 0 || overallComment.trim() !== ''
  const isVideoDirty = videoComments.length > 0 || videoOverallComment.trim() !== ''
  const isDirty = isCanvasDirty || isVideoDirty

  const itemRedlines = useMemo(() => {
    if (!item) return []
    return existingRedlines.filter((r) => r.media_id === item.id && r.id !== activeEditId)
  }, [existingRedlines, item, activeEditId])

  const redlineCountByMediaId = useMemo(() => {
    const map = new Map<number, number>()
    for (const r of existingRedlines) {
      if (r.media_id !== null) map.set(r.media_id, (map.get(r.media_id) || 0) + 1)
    }
    return map
  }, [existingRedlines])

  const flashSaved = useCallback((msg: string) => {
    setSavedBanner(msg)
    window.setTimeout(() => setSavedBanner((cur) => (cur === msg ? '' : cur)), 2800)
  }, [])

  const setMarksFresh = useCallback((next: VectorMark[]) => {
    setHistory({ past: [], present: next, future: [] })
  }, [])

  const pushMarks = useCallback((updater: (prev: VectorMark[]) => VectorMark[]) => {
    setHistory((h) => ({
      past: [...h.past.slice(-99), h.present],
      present: updater(h.present),
      future: [],
    }))
  }, [])

  const mutateMarks = useCallback((updater: (prev: VectorMark[]) => VectorMark[]) => {
    setHistory((h) => ({ ...h, present: updater(h.present) }))
  }, [])

  const undo = useCallback(() => {
    setHistory((h) => {
      if (!h.past.length) return h
      const previous = h.past[h.past.length - 1]
      return {
        past: h.past.slice(0, -1),
        present: previous,
        future: [h.present, ...h.future.slice(0, 99)],
      }
    })
  }, [])

  const redo = useCallback(() => {
    setHistory((h) => {
      if (!h.future.length) return h
      const next = h.future[0]
      return {
        past: [...h.past.slice(-99), h.present],
        present: next,
        future: h.future.slice(1),
      }
    })
  }, [])

  const resetForItem = useCallback(() => {
    setActiveEditId(null)
    setTool(readOnly ? 'inspect' : 'pen')
    setHistory({ past: [], present: [], future: [] })
    setDrawing(false)
    setDraggingPinIdx(null)
    setHoveredPinIdx(null)
    setView({ zoom: 1, pan: { x: 0, y: 0 } })
    setOverallComment('')
    setPendingText(null)
    setVideoComments([])
    setVideoOverallComment('')
    setCommentInput('')
    setCapturedFrame(null)
    setRate(1)
    setPaused(true)
    setCurrentTime(0)
    setDuration(0)
    setLoopA(null)
    setLoopB(null)
    setSaveError('')
  }, [readOnly])

  const trySwitch = useCallback(
    (nextIdx: number) => {
      if (isDirty && !window.confirm('You have unsaved marks or comments. Switch media without saving?')) return
      const wrapped = (nextIdx + mediaList.length) % mediaList.length
      setIndex(wrapped)
      resetForItem()
    },
    [isDirty, mediaList.length, resetForItem],
  )

  const tryClose = useCallback(() => {
    if (isDirty && !window.confirm('Discard unsaved annotations/comments?')) return
    onClose()
  }, [isDirty, onClose])

  // Render saved overlay + current marks
  useEffect(() => {
    const c = canvasRef.current
    if (!c || !activeCanvasMode) return
    const ctx = c.getContext('2d')
    if (!ctx) return
    const w = c.width
    const h = c.height
    ctx.clearRect(0, 0, w, h)

    if (showSavedOverlay && !capturedFrame) {
      for (const rl of itemRedlines) {
        if (rl.kind === 'image_redline') {
          drawMarksOnCanvas(ctx, w, h, rl.annotations as VectorMark[], 0.42, null)
        }
      }
    }
    drawMarksOnCanvas(ctx, w, h, marks, 1, hoveredPinIdx)
  }, [marks, canvasSize, activeCanvasMode, showSavedOverlay, capturedFrame, itemRedlines, hoveredPinIdx])

  // Spacebar pan tracking
  useEffect(() => {
    const onDown = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (t && ['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName)) return
      if (e.code === 'Space' && activeCanvasMode) {
        e.preventDefault()
        setSpaceDown(true)
      }
    }
    const onUp = (e: KeyboardEvent) => {
      if (e.code === 'Space') setSpaceDown(false)
    }
    const onBlur = () => setSpaceDown(false)
    window.addEventListener('keydown', onDown)
    window.addEventListener('keyup', onUp)
    window.addEventListener('blur', onBlur)
    return () => {
      window.removeEventListener('keydown', onDown)
      window.removeEventListener('keyup', onUp)
      window.removeEventListener('blur', onBlur)
    }
  }, [activeCanvasMode])

  const zoomAtPoint = useCallback((delta: number, clientX?: number, clientY?: number) => {
    const rect = clientX !== undefined && clientY !== undefined ? stageRef.current?.getBoundingClientRect() : null
    setView((prev) => {
      const nextZoom = Math.max(0.5, Math.min(5, +(prev.zoom + delta).toFixed(2)))
      if (nextZoom === prev.zoom) return prev
      if (rect && clientX !== undefined && clientY !== undefined) {
        const cx = clientX - (rect.left + rect.width / 2)
        const cy = clientY - (rect.top + rect.height / 2)
        const ratio = nextZoom / prev.zoom
        return {
          zoom: nextZoom,
          pan: {
            x: cx - (cx - prev.pan.x) * ratio,
            y: cy - (cy - prev.pan.y) * ratio,
          },
        }
      }
      return { ...prev, zoom: nextZoom }
    })
  }, [])

  // Native non-passive wheel listener so preventDefault() stops page scroll without console warnings
  useEffect(() => {
    const el = stageRef.current
    if (!el || !activeCanvasMode) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const delta = e.deltaY < 0 ? 0.18 : -0.18
      zoomAtPoint(delta, e.clientX, e.clientY)
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [activeCanvasMode, zoomAtPoint])

  const setNativePixelZoom = useCallback(() => {
    const img = imgRef.current
    if (!img || !img.naturalWidth || !img.clientWidth) {
      setView({ zoom: 1, pan: { x: 0, y: 0 } })
      return
    }
    const ratio = img.naturalWidth / img.clientWidth
    setView({ zoom: Math.max(0.5, Math.min(5, +ratio.toFixed(2))), pan: { x: 0, y: 0 } })
  }, [])

  const handleSave = useCallback(
    async (opts?: { closeAfter?: boolean; nextAfter?: boolean }) => {
      if (!item && !capturedFrame) return
      if (saving) return
      setSaveError('')
      setSaving(true)
      try {
        if (isVideo && !capturedFrame) {
          if (!videoComments.length && !videoOverallComment.trim()) return
          const payload = {
            annotations: videoComments.map((c) => ({ t: c.t, s: c.s })),
            overall_comment: videoOverallComment.trim(),
            timestamp_sec: videoComments[0]?.t ?? currentTime,
          }
          if (activeEditId) {
            await api.updateRedline(reviewId, activeEditId, payload)
          } else {
            await api.createRedline(reviewId, {
              media_id: item?.id ?? null,
              media_filename: item?.filename || 'video',
              kind: 'video_comments',
              author_name: guestName || undefined,
              ...payload,
            })
          }
          setVideoComments([])
          setVideoOverallComment('')
          setActiveEditId(null)
          onSaved('Saved video comments')
          flashSaved('Video comments saved ✓')
          if (opts?.closeAfter) onClose()
          else if (opts?.nextAfter && mediaList.length > 1) {
            setIndex((i) => (i + 1) % mediaList.length)
            resetForItem()
          }
        } else {
          if (!marks.length && !overallComment.trim()) return
          const kind = capturedFrame ? capturedFrame.kind : 'image_redline'
          const ts = capturedFrame ? capturedFrame.time : null
          const isDataUrl = capturedFrame?.dataUrl.startsWith('data:')
          if (activeEditId) {
            await api.updateRedline(reviewId, activeEditId, {
              annotations: marks as unknown as Array<Record<string, unknown>>,
              overall_comment: overallComment.trim(),
              timestamp_sec: ts,
              frame_data_url: isDataUrl ? capturedFrame?.dataUrl : null,
            })
          } else {
            await api.createRedline(reviewId, {
              media_id: capturedFrame?.mediaId ?? item?.id ?? null,
              media_filename: capturedFrame?.mediaFilename || item?.filename || 'image',
              kind,
              timestamp_sec: ts,
              annotations: marks as unknown as Array<Record<string, unknown>>,
              overall_comment: overallComment.trim(),
              frame_data_url: isDataUrl ? capturedFrame?.dataUrl : null,
              author_name: guestName || undefined,
            })
          }
          setMarksFresh([])
          setOverallComment('')
          setActiveEditId(null)
          const msg = capturedFrame
            ? capturedFrame.kind === 'model3d_redline'
              ? 'Saved 3D snapshot redline'
              : `Saved frame redline @ ${fmtTime(capturedFrame.time || 0)}`
            : activeEditId
              ? 'Updated redline PNG'
              : 'Saved redline PNG'
          onSaved(msg)
          flashSaved(`${msg} ✓`)
          if (capturedFrame && isVideo) {
            // Return cleanly to the video while preserving any queued videoComments!
            setCapturedFrame(null)
            setView({ zoom: 1, pan: { x: 0, y: 0 } })
          }
          if (opts?.closeAfter) {
            onClose()
          } else if (opts?.nextAfter && mediaList.length > 1) {
            if (isVideo && (videoComments.length > 0 || videoOverallComment.trim() !== '')) {
              if (!window.confirm('You still have unsaved video comments. Advance to next media without saving them?')) {
                return
              }
            }
            setIndex((i) => (i + 1) % mediaList.length)
            resetForItem()
          }
        }
      } catch (ex) {
        setSaveError(errorMessage(ex, 'Could not save redline.'))
      } finally {
        setSaving(false)
      }
    },
    [
      item,
      capturedFrame,
      saving,
      isVideo,
      videoComments,
      videoOverallComment,
      currentTime,
      activeEditId,
      reviewId,
      marks,
      overallComment,
      guestName,
      setMarksFresh,
      onSaved,
      flashSaved,
      onClose,
      mediaList.length,
      resetForItem,
    ],
  )

  // Keyboard shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      // The Community Hub composer is open on top of the viewer: its keys are not ours
      if (document.querySelector('.above-studio')) return
      const isInput = Boolean(t && ['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName))
      if (!readOnly && (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
        e.preventDefault()
        if (isDirty) handleSave()
        return
      }
      if (!readOnly && !isInput && (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault()
        if (e.shiftKey) redo()
        else undo()
        return
      }
      if (!readOnly && !isInput && (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'y') {
        e.preventDefault()
        redo()
        return
      }
      if (isInput) return
      if (e.key === 'Escape') {
        e.preventDefault()
        if (pendingText) setPendingText(null)
        else tryClose()
      } else if (e.metaKey || e.ctrlKey || e.altKey) {
        return
      } else if (activeCanvasMode) {
        const map: Record<string, ToolId> = {
          v: 'inspect',
          d: 'pen',
          h: 'highlight',
          a: 'arrow',
          r: 'box',
          o: 'circle',
          t: 'text',
          c: 'pin',
        }
        const nextTool = map[e.key.toLowerCase()]
        if (nextTool && !readOnly) setTool(nextTool)
        else if (e.key === '+' || e.key === '=') zoomAtPoint(0.25)
        else if (e.key === '-') zoomAtPoint(-0.25)
        else if (e.key === '0') {
          setView({ zoom: 1, pan: { x: 0, y: 0 } })
        } else if (e.key === '1') setNativePixelZoom()
        else if (e.key === 'ArrowLeft' && mediaList.length > 1 && !capturedFrame) trySwitch(index - 1)
        else if (e.key === 'ArrowRight' && mediaList.length > 1 && !capturedFrame) trySwitch(index + 1)
      } else if (isVideo && videoRef.current) {
        if (e.key === ' ') {
          e.preventDefault()
          if (videoRef.current.paused) videoRef.current.play().catch(() => {})
          else videoRef.current.pause()
        } else if (e.key === ',' || e.key === '.') {
          e.preventDefault()
          videoRef.current.pause()
          videoRef.current.currentTime = Math.max(0, videoRef.current.currentTime + (e.key === ',' ? -1 : 1) / fps)
        } else if (e.key.toLowerCase() === 'i') {
          setLoopA(videoRef.current.currentTime)
        } else if (e.key.toLowerCase() === 'o') {
          setLoopB(videoRef.current.currentTime)
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [
    readOnly,
    activeCanvasMode,
    capturedFrame,
    isVideo,
    index,
    mediaList.length,
    tryClose,
    trySwitch,
    undo,
    redo,
    handleSave,
    isDirty,
    pendingText,
    zoomAtPoint,
    setNativePixelZoom,
    fps,
  ])

  const getNormPoint = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    return {
      x: Math.max(0, Math.min(1, r.width > 0 ? (e.clientX - r.left) / r.width : 0)),
      y: Math.max(0, Math.min(1, r.height > 0 ? (e.clientY - r.top) / r.height : 0)),
    }
  }

  const findPinAt = (pt: { x: number; y: number }): number | null => {
    const w = Math.max(1, canvasSize.w)
    const h = Math.max(1, canvasSize.h)
    const hitPx = Math.max(14, Math.round(w / 72)) * 1.4
    const px = pt.x * w
    const py = pt.y * h
    for (let i = marks.length - 1; i >= 0; i--) {
      const m = marks[i]
      if (m.tool === 'pin' && m.points[0]) {
        const dx = m.points[0].x * w - px
        const dy = m.points[0].y * h - py
        if (Math.hypot(dx, dy) <= hitPx) return i
      }
    }
    return null
  }

  const onPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (e.button !== 0 && e.button !== 1) return
    // Middle-click, Spacebar+drag, Inspect tool, or readOnly mode pans cleanly
    if (readOnly || e.button === 1 || spaceDown || tool === 'inspect') {
      const pt = getNormPoint(e)
      if (!readOnly && tool === 'inspect' && !spaceDown && e.button === 0) {
        const hitPin = findPinAt(pt)
        if (hitPin !== null) {
          e.currentTarget.setPointerCapture(e.pointerId)
          pushMarks((prev) => prev.map((m) => ({ ...m })))
          setDraggingPinIdx(hitPin)
          return
        }
      }
      e.preventDefault()
      e.currentTarget.setPointerCapture(e.pointerId)
      setPanning({ sx: e.clientX, sy: e.clientY, ox: pan.x, oy: pan.y })
      return
    }
    const pt = getNormPoint(e)
    if (tool === 'text') {
      textCommittedRef.current = false
      setPendingText({ x: pt.x, y: pt.y, value: '' })
      return
    }
    if (tool === 'pin') {
      const hitPin = findPinAt(pt)
      if (hitPin !== null) {
        e.currentTarget.setPointerCapture(e.pointerId)
        pushMarks((prev) => prev.map((m) => ({ ...m })))
        setDraggingPinIdx(hitPin)
        return
      }
      pushMarks((prev) => [...prev, { tool: 'pin', points: [pt], text: '', color }])
      return
    }
    e.currentTarget.setPointerCapture(e.pointerId)
    setDrawing(true)
    const activeColor = tool === 'highlight' && color === '#e5534b' ? '#f5c542' : color
    pushMarks((prev) => [...prev, { tool, points: [pt], color: activeColor, stroke_width: strokeSize }])
  }

  const onPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (panning) {
      setView((prev) => ({
        ...prev,
        pan: { x: panning.ox + (e.clientX - panning.sx), y: panning.oy + (e.clientY - panning.sy) },
      }))
      return
    }
    const pt = getNormPoint(e)
    if (draggingPinIdx !== null) {
      mutateMarks((prev) => prev.map((m, i) => (i === draggingPinIdx ? { ...m, points: [pt] } : m)))
      return
    }
    if (!drawing) {
      const hit = readOnly ? null : findPinAt(pt)
      if (hit !== hoveredPinIdx) setHoveredPinIdx(hit)
      return
    }
    mutateMarks((prev) =>
      prev.map((m, i) => {
        if (i !== prev.length - 1) return m
        if (m.tool === 'arrow' || m.tool === 'box' || m.tool === 'circle') {
          return { ...m, points: [m.points[0], pt] }
        }
        return { ...m, points: [...m.points, pt] }
      }),
    )
  }

  const onPointerUp = () => {
    setDrawing(false)
    setDraggingPinIdx(null)
    setPanning(null)
  }

  const commitText = () => {
    if (textCommittedRef.current) return
    textCommittedRef.current = true
    if (pendingText && pendingText.value.trim()) {
      pushMarks((prev) => [
        ...prev,
        {
          tool: 'text',
          points: [{ x: pendingText.x, y: pendingText.y }],
          text: pendingText.value.trim(),
          color,
        },
      ])
    }
    setPendingText(null)
  }

  const captureVideoFrame = () => {
    const v = videoRef.current
    if (!v || !v.videoWidth) return
    v.pause()
    const off = document.createElement('canvas')
    off.width = v.videoWidth
    off.height = v.videoHeight
    const ctx = off.getContext('2d')
    if (!ctx) return
    try {
      ctx.drawImage(v, 0, 0, off.width, off.height)
      const dataUrl = off.toDataURL('image/png')
      setCapturedFrame({
        dataUrl,
        time: v.currentTime,
        w: off.width,
        h: off.height,
        kind: 'video_frame_redline',
        mediaId: item?.id ?? null,
        mediaFilename: item?.filename,
      })
      setCanvasSize({ w: off.width, h: off.height })
      setView({ zoom: 1, pan: { x: 0, y: 0 } })
      setMarksFresh([])
      setOverallComment('')
      setActiveEditId(null)
      setSaveError('')
      setTool('pen')
    } catch (ex) {
      setSaveError(errorMessage(ex, 'Could not capture video frame.'))
    }
  }

  const loadRedlineForEdit = (rl: RedlineEntry) => {
    if (rl.kind === 'video_comments') {
      if (isVideoDirty && !window.confirm('Replace current unsaved video comments to edit this saved note?')) return
      setActiveEditId(rl.id)
      setVideoComments(
        rl.annotations
          .filter((a) => a.s || a.text)
          .map((a) => ({ t: a.t ?? 0, s: a.s || a.text || '' })),
      )
      setVideoOverallComment(rl.overall_comment || '')
      setCapturedFrame(null)
      return
    }
    if (isCanvasDirty && !window.confirm('Replace current unsaved marks to edit this saved redline?')) return
    setActiveEditId(rl.id)
    setMarksFresh(rl.annotations as VectorMark[])
    setOverallComment(rl.overall_comment || '')
    setView({ zoom: 1, pan: { x: 0, y: 0 } })
    if (rl.kind === 'video_frame_redline' || rl.kind === 'model3d_redline') {
      setCapturedFrame({
        dataUrl: rl.base_frame_url || rl.image_url,
        time: rl.timestamp_sec,
        w: 1280,
        h: 720,
        kind: rl.kind,
        mediaId: rl.media_id,
        mediaFilename: rl.media_filename,
      })
    }
    setTool('pen')
  }

  const addVideoComment = () => {
    const text = commentInput.trim()
    if (!text) return
    const t = videoRef.current ? videoRef.current.currentTime : currentTime
    setVideoComments((prev) => [...prev, { t, s: text }].sort((a, b) => a.t - b.t))
    setCommentInput('')
  }

  if (!item && !capturedFrame) return null

  const pinEntries = marks
    .map((m, idx) => ({ mark: m, markIndex: idx }))
    .filter((x) => x.mark.tool === 'pin')

  const stageBg = backdrop === 'dark' ? '#141517' : backdrop === 'gray' ? '#7a7a7a' : '#f5f3ee'
  const itemLabel = item?.caption || item?.filename
  const headerTitle =
    capturedFrame?.mediaFilename || (item?.subject && itemLabel ? `${item.subject} · ${itemLabel}` : itemLabel) || 'Snapshot'

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Redline and Media Studio">
      <div className="studio">
        {/* Top bar */}
        <div className="studio-bar">
          <strong className="studio-title" style={{ marginRight: 8, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 420 }}>
            {headerTitle}
          </strong>
          {mediaList.length > 0 && (
            <span className="pill mono">{index + 1} / {mediaList.length}</span>
          )}
          {activeEditId && (
            <span className="pill blue">Editing Redline #{activeEditId}</span>
          )}
          {capturedFrame && (
            <span className="pill amber mono">
              {capturedFrame.kind === 'model3d_redline'
                ? '3D Snapshot'
                : `Frame @ ${fmtTime(capturedFrame.time || 0)}`}
            </span>
          )}
          {savedBanner && (
            <span className="pill green"><Check size={11} /> {savedBanner}</span>
          )}
          {mediaList.length > 1 && !capturedFrame && (
            <>
              <button className="btn sm" onClick={() => trySwitch(index - 1)} title="Previous (←)">
                <ChevronLeft size={14} />
              </button>
              <button className="btn sm" onClick={() => trySwitch(index + 1)} title="Next (→)">
                <ChevronRight size={14} />
              </button>
            </>
          )}
          <div className="studio-actions" style={{ marginLeft: 'auto', display: 'flex', gap: 6, alignItems: 'center' }}>
            {onShare && item && (
              <button
                className="btn sm share-btn"
                onClick={() => onShare(`media:${item.id}`, item.caption || '')}
                title="Post this image or clip to the Community Hub"
              >
                <Users size={12} /> Share
              </button>
            )}
            {!readOnly && onCreateTicket && (
              <button
                className="btn sm"
                onClick={() => onCreateTicket(item?.filename || capturedFrame?.mediaFilename || '', isVideo ? currentTime : capturedFrame?.time ?? null)}
                title="File a ticket linked to this media/timestamp"
              >
                <Plus size={12} /> Ticket
              </button>
            )}
            {activeCanvasMode && (
              <>
                <button className="btn sm" onClick={() => zoomAtPoint(-0.25)} title="Zoom out (-)">
                  <ZoomOut size={13} />
                </button>
                <span className="mono muted" style={{ fontSize: 11, minWidth: 38, textAlign: 'center' }}>
                  {Math.round(zoom * 100)}%
                </span>
                <button className="btn sm" onClick={() => zoomAtPoint(0.25)} title="Zoom in (+)">
                  <ZoomIn size={13} />
                </button>
                <button className="btn sm mono" onClick={setNativePixelZoom} title="Native 1:1 pixels (1)">
                  1:1
                </button>
                <button className="btn sm" onClick={() => setView({ zoom: 1, pan: { x: 0, y: 0 } })} title="Fit to window (0)">
                  <RotateCcw size={13} />
                </button>
                {itemRedlines.some((r) => r.kind === 'image_redline') && !capturedFrame && (
                  <button
                    className={`btn sm ${showSavedOverlay ? 'selected' : ''}`}
                    onClick={() => setShowSavedOverlay((s) => !s)}
                    title="Toggle previous saved redlines overlay"
                  >
                    {showSavedOverlay ? <Eye size={13} /> : <EyeOff size={13} />}
                  </button>
                )}
                <select
                  aria-label="Backdrop"
                  value={backdrop}
                  onChange={(e) => setBackdrop(e.target.value as 'dark' | 'gray' | 'light')}
                  style={{ height: 26, padding: '0 6px', fontSize: 11 }}
                >
                  <option value="dark">Dark BG</option>
                  <option value="gray">50% Gray</option>
                  <option value="light">Light BG</option>
                </select>
              </>
            )}
            <button className="btn ghost sm studio-close" onClick={tryClose} title="Close (Esc)">
              <X size={16} />
            </button>
          </div>
        </div>

        {/* Tools bar (hidden in read-only image viewer mode; video playback bar still shown!) */}
        {(!readOnly || !activeCanvasMode) && (
        <div className="studio-bar studio-tools" style={{ background: '#191b1e' }}>
          {activeCanvasMode ? (
            <>
              {([
                ['inspect', 'Pan', 'V', MousePointer],
                ['pen', 'Pen', 'D', Pen],
                ['highlight', 'HL', 'H', Highlighter],
                ['arrow', 'Arrow', 'A', MoveUpRight],
                ['box', 'Box', 'R', Square],
                ['circle', 'Circle', 'O', Circle],
                ['text', 'Text', 'T', Type],
                ['pin', 'Pin', 'C', MapPin],
              ] as const).map(([id, label, key, Icon]) => (
                <button
                  key={id}
                  className={`btn sm ${tool === id ? 'primary' : ''}`}
                  onClick={() => setTool(id)}
                >
                  <Icon size={13} /> {label}<span className="key-hint"> ({key})</span>
                </button>
              ))}

              <span className="tool-divider" />

              {/* 4 quick colors */}
              <div className="color-swatches" role="group" aria-label="Stroke color">
                {COLORS.map((c) => (
                  <button
                    key={c.hex}
                    type="button"
                    className={`swatch ${color === c.hex ? 'active' : ''}`}
                    style={{ background: c.hex }}
                    title={c.label}
                    onClick={() => setColor(c.hex)}
                  />
                ))}
              </div>

              {/* Stroke size */}
              <div className="seg-group" role="group" aria-label="Stroke width">
                {(['sm', 'md', 'lg'] as const).map((sz) => (
                  <button
                    key={sz}
                    type="button"
                    className={`btn sm ${strokeSize === sz ? 'selected' : ''}`}
                    onClick={() => setStrokeSize(sz)}
                    title={`Stroke ${sz.toUpperCase()}`}
                  >
                    {sz === 'sm' ? 'S' : sz === 'md' ? 'M' : 'L'}
                  </button>
                ))}
              </div>

              <span className="tool-divider" />

              <button className="btn sm" disabled={!canUndo} onClick={undo} title="Undo (Ctrl+Z)">
                <Undo2 size={13} />
              </button>
              <button className="btn sm" disabled={!canRedo} onClick={redo} title="Redo (Ctrl+Shift+Z)">
                <Redo2 size={13} />
              </button>
              <button className="btn sm" disabled={!marks.length} onClick={() => pushMarks(() => [])} title="Clear all marks">
                <Trash2 size={13} />
              </button>
              {capturedFrame && isVideo && (
                <button
                  className="btn sm"
                  onClick={() => {
                    if (isCanvasDirty && !window.confirm('Discard unsaved frame annotations and return to video?')) return
                    setCapturedFrame(null)
                    setView({ zoom: 1, pan: { x: 0, y: 0 } })
                    setMarksFresh([])
                    setOverallComment('')
                    setActiveEditId(null)
                  }}
                >
                  Back to video
                </button>
              )}
            </>
          ) : (
            <>
              <button
                className="btn sm"
                onClick={() => {
                  const v = videoRef.current
                  if (!v) return
                  if (v.paused) v.play().catch(() => {})
                  else v.pause()
                }}
              >
                {paused ? <Play size={13} /> : <Pause size={13} />} {paused ? 'Play' : 'Pause'}
              </button>
              {[0.25, 0.5, 1].map((r) => (
                <button
                  key={r}
                  className={`btn sm ${rate === r ? 'primary' : ''}`}
                  onClick={() => {
                    setRate(r)
                    if (videoRef.current) videoRef.current.playbackRate = r
                  }}
                >
                  {r}x
                </button>
              ))}
              <button
                className="btn sm"
                title={`Back 1 frame at ${fps}fps (,)`}
                onClick={() => {
                  if (!videoRef.current) return
                  videoRef.current.pause()
                  videoRef.current.currentTime = Math.max(0, videoRef.current.currentTime - 1 / fps)
                }}
              >
                <SkipBack size={13} />
              </button>
              <button
                className="btn sm"
                title={`Forward 1 frame at ${fps}fps (.)`}
                onClick={() => {
                  if (!videoRef.current) return
                  videoRef.current.pause()
                  videoRef.current.currentTime += 1 / fps
                }}
              >
                <SkipForward size={13} />
              </button>
              <select
                aria-label="Frame step FPS"
                value={fps}
                onChange={(e) => setFps(Number(e.target.value) as 24 | 30 | 60)}
                style={{ height: 26, padding: '0 6px', fontSize: 11 }}
              >
                <option value={24}>24fps</option>
                <option value={30}>30fps</option>
                <option value={60}>60fps</option>
              </select>
              <span className="pill mono">{fmtTime(currentTime)}</span>

              {/* A-B Loop controls */}
              <span className="tool-divider" />
              <button
                className={`btn sm ${loopA !== null ? 'amber' : ''}`}
                onClick={() => setLoopA(videoRef.current ? videoRef.current.currentTime : currentTime)}
                title="Set A-B loop start (I)"
              >
                A: {loopA !== null ? fmtTime(loopA) : '—'}
              </button>
              <button
                className={`btn sm ${loopB !== null ? 'amber' : ''}`}
                onClick={() => setLoopB(videoRef.current ? videoRef.current.currentTime : currentTime)}
                title="Set A-B loop end (O)"
              >
                B: {loopB !== null ? fmtTime(loopB) : '—'}
              </button>
              {(loopA !== null || loopB !== null) && (
                <button className="btn ghost sm" onClick={() => { setLoopA(null); setLoopB(null) }} title="Clear A-B loop">
                  <Repeat size={12} /> Clear
                </button>
              )}

              {!readOnly && (
                <button className="btn sm amber" onClick={captureVideoFrame}>
                  <Camera size={13} /> Annotate Frame
                </button>
              )}
            </>
          )}

          {!readOnly && (
            <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
              <button
                className="btn sm success"
                disabled={saving || (activeCanvasMode ? !isCanvasDirty : !isVideoDirty)}
                onClick={() => handleSave({ closeAfter: false })}
                title="Save and stay in studio (Ctrl+S)"
              >
                <Save size={13} /> {saving ? 'Saving…' : activeEditId ? 'Update' : isVideo && !capturedFrame ? 'Save Notes' : 'Save'}
              </button>
              {mediaList.length > 1 && !capturedFrame && (
                <button
                  className="btn sm primary"
                  disabled={saving || (activeCanvasMode ? !isCanvasDirty : !isVideoDirty)}
                  onClick={() => handleSave({ nextAfter: true })}
                  title="Save and advance to next media"
                >
                  Save & Next →
                </button>
              )}
            </div>
          )}
        </div>
        )}

        {saveError && (
          <div style={{ background: '#4a2626', color: '#f6a09a', padding: '6px 12px', fontSize: 12 }}>
            Save failed: {saveError}
          </div>
        )}

        {/* Main stage + side panel */}
        <div className="studio-body">
          <div
            ref={stageRef}
            className="studio-stage"
            style={{ background: stageBg, flexDirection: 'column' }}
            onTouchStart={(e) => {
              const t = e.touches[0]
              swipeStart.current = e.touches.length === 1 ? { x: t.clientX, y: t.clientY } : null
            }}
            onTouchEnd={(e) => {
              // Swipe left/right for the next/previous picture, only while nothing is being drawn
              const start = swipeStart.current
              swipeStart.current = null
              if (!start || mediaList.length < 2 || capturedFrame) return
              if (activeCanvasMode && (tool !== 'inspect' || zoom > 1.01)) return
              const t = e.changedTouches[0]
              const dx = t.clientX - start.x
              const dy = t.clientY - start.y
              if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy) * 1.5) trySwitch(dx < 0 ? index + 1 : index - 1)
            }}
          >
            {activeCanvasMode ? (
              <div
                className="canvas-wrap"
                style={{ transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})` }}
              >
                <img
                  ref={imgRef}
                  src={capturedFrame ? capturedFrame.dataUrl : item?.url}
                  alt={headerTitle}
                  onLoad={(e) => {
                    const im = e.currentTarget
                    setCanvasSize({ w: im.naturalWidth || 1200, h: im.naturalHeight || 800 })
                  }}
                />
                <canvas
                  ref={canvasRef}
                  width={canvasSize.w}
                  height={canvasSize.h}
                  style={{
                    cursor:
                      panning
                        ? 'grabbing'
                        : spaceDown || tool === 'inspect'
                          ? 'grab'
                          : tool === 'text'
                            ? 'text'
                            : hoveredPinIdx !== null
                              ? 'move'
                              : 'crosshair',
                  }}
                  onPointerDown={onPointerDown}
                  onPointerMove={onPointerMove}
                  onPointerUp={onPointerUp}
                  onPointerCancel={onPointerUp}
                  onMouseDown={(e) => {
                    if (e.button === 1) e.preventDefault()
                  }}
                />
                {pendingText && (
                  <div
                    style={{
                      position: 'absolute',
                      left: `${pendingText.x * 100}%`,
                      top: `${pendingText.y * 100}%`,
                      zIndex: 5,
                    }}
                  >
                    <input
                      autoFocus
                      value={pendingText.value}
                      onChange={(e) => setPendingText({ ...pendingText, value: e.target.value })}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault()
                          commitText()
                        } else if (e.key === 'Escape') {
                          e.stopPropagation()
                          setPendingText(null)
                        }
                      }}
                      onBlur={commitText}
                      placeholder="Label, then Enter"
                      style={{
                        padding: '4px 7px',
                        border: `2px solid ${color}`,
                        background: '#fff',
                        color: color === '#f5c542' ? '#1a1c20' : color,
                        fontWeight: 600,
                        minWidth: 160,
                      }}
                    />
                  </div>
                )}
              </div>
            ) : (
              <div className="video-stage-wrap">
                <video
                  ref={videoRef}
                  className="studio-video"
                  src={item?.url}
                  controls
                  loop
                  playsInline
                  onLoadedMetadata={(e) => {
                    const v = e.currentTarget
                    setDuration(v.duration || 0)
                    setPaused(v.paused)
                    v.playbackRate = rate
                  }}
                  onPlay={() => setPaused(false)}
                  onPause={() => setPaused(true)}
                  onTimeUpdate={(e) => {
                    const v = e.currentTarget
                    const t = v.currentTime
                    setCurrentTime(t)
                    if (loopA !== null && loopB !== null && loopB > loopA + 0.05 && t >= loopB) {
                      v.currentTime = loopA
                    }
                  }}
                />
                {/* Interactive comment & A-B loop marker timeline */}
                {duration > 0 && (
                  <div
                    className="video-timeline"
                    onClick={(e) => {
                      const rect = e.currentTarget.getBoundingClientRect()
                      const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
                      if (videoRef.current) videoRef.current.currentTime = frac * duration
                    }}
                    title="Click to scrub timeline"
                  >
                    <div className="video-timeline-progress" style={{ width: `${(currentTime / duration) * 100}%` }} />
                    {loopA !== null && loopB !== null && loopB > loopA && (
                      <div
                        className="video-timeline-loop"
                        style={{
                          left: `${(loopA / duration) * 100}%`,
                          width: `${((loopB - loopA) / duration) * 100}%`,
                        }}
                      />
                    )}
                    {videoComments.map((c, idx) => (
                      <button
                        key={idx}
                        type="button"
                        className="video-timeline-marker"
                        style={{ left: `${Math.min(100, (c.t / duration) * 100)}%` }}
                        title={`${fmtTime(c.t)} — ${c.s}`}
                        onClick={(e) => {
                          e.stopPropagation()
                          if (videoRef.current) {
                            videoRef.current.currentTime = c.t
                            videoRef.current.pause()
                          }
                        }}
                      />
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Right comments & pins rail (hidden for read-only viewers) */}
          {!readOnly && (
          <div className="studio-side">
            {activeCanvasMode ? (
              <>
                <div className="eyebrow">Overall Comment</div>
                <textarea
                  rows={3}
                  value={overallComment}
                  onChange={(e) => setOverallComment(e.target.value)}
                  placeholder="Rendered cleanly below the redline PNG for the agent..."
                  style={{ padding: '7px 9px', fontSize: 12 }}
                />
                <div className="eyebrow" style={{ marginTop: 4 }}>
                  Pin Comments ({pinEntries.length})
                </div>
                {pinEntries.length === 0 ? (
                  <p className="muted" style={{ fontSize: 11.5 }}>
                    <span className="desktop-hint">Press <strong>C</strong> and click the image to drop numbered callouts. Drag any pin to reposition; hold <strong>Space</strong> to pan.</span>
                    <span className="touch-hint">Pick Pin, then tap the image to drop numbered callouts. Drag a pin to move it. With Pan picked, swipe left or right for the next picture.</span>
                  </p>
                ) : (
                  pinEntries.map(({ mark, markIndex }, idx) => (
                    <div
                      className={`pin-item ${hoveredPinIdx === markIndex ? 'hovered' : ''}`}
                      key={markIndex}
                      onMouseEnter={() => setHoveredPinIdx(markIndex)}
                      onMouseLeave={() => setHoveredPinIdx((cur) => (cur === markIndex ? null : cur))}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                        <span className="pin-badge" style={{ background: mark.color || 'var(--orange)' }}>{idx + 1}</span>
                        <span className="muted mono" style={{ fontSize: 10.5 }}>Pin #{idx + 1}</span>
                        <button
                          className="btn ghost sm"
                          style={{ marginLeft: 'auto' }}
                          onClick={() => pushMarks((prev) => prev.filter((_, i) => i !== markIndex))}
                          title="Delete pin"
                        >
                          <Trash2 size={12} />
                        </button>
                      </div>
                      <input
                        type="text"
                        value={mark.text || ''}
                        autoFocus={!mark.text}
                        placeholder="Describe what to change here..."
                        onChange={(e) =>
                          mutateMarks((prev) =>
                            prev.map((m, i) => (i === markIndex ? { ...m, text: e.target.value } : m)),
                          )
                        }
                        style={{ padding: '6px 8px', fontSize: 12 }}
                      />
                    </div>
                  ))
                )}

                {/* Existing saved redlines on this image (click to reopen & edit) */}
                {itemRedlines.length > 0 && (
                  <div style={{ marginTop: 8, paddingTop: 8, borderTop: '1px solid var(--line)' }}>
                    <div className="eyebrow" style={{ marginBottom: 6 }}>
                      Saved on this media ({itemRedlines.length})
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                      {itemRedlines.map((rl) => (
                        <div className="pin-item" key={rl.id} style={{ fontSize: 11.5 }}>
                          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                            <span className="mono muted">#{rl.id} · {rl.annotations.length} marks</span>
                            {onShare && rl.image_url && (
                              <button
                                className="btn ghost sm"
                                onClick={() => onShare(`redline:${rl.id}`, rl.overall_comment || '')}
                                title="Post this redline to the Community Hub"
                              >
                                <Users size={11} /> Share
                              </button>
                            )}
                            {!rl.collected_at && (
                              <button className="btn ghost sm" onClick={() => loadRedlineForEdit(rl)}>
                                Edit
                              </button>
                            )}
                          </div>
                          {rl.overall_comment && <div className="muted">{rl.overall_comment}</div>}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </>
            ) : (
              <>
                <div className="eyebrow">Timestamped Comments ({videoComments.length})</div>
                <div style={{ display: 'flex', gap: 6 }}>
                  <input
                    type="text"
                    value={commentInput}
                    onChange={(e) => setCommentInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault()
                        addVideoComment()
                      }
                    }}
                    placeholder={`Note at ${fmtTime(currentTime)}…`}
                    style={{ flex: 1, padding: '6px 8px', fontSize: 12 }}
                  />
                  <button className="btn sm primary" onClick={addVideoComment}>Add</button>
                </div>
                {videoComments.map((c, idx) => (
                  <div
                    key={idx}
                    className="vcomment-item"
                    onClick={() => {
                      if (videoRef.current) {
                        videoRef.current.currentTime = c.t
                        videoRef.current.pause()
                      }
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 3 }}>
                      <span className="pill amber mono">{fmtTime(c.t)}</span>
                      <button
                        className="btn ghost sm"
                        onClick={(e) => {
                          e.stopPropagation()
                          setVideoComments((prev) => prev.filter((_, i) => i !== idx))
                        }}
                      >
                        <Trash2 size={11} />
                      </button>
                    </div>
                    <div>{c.s}</div>
                  </div>
                ))}
                <div className="eyebrow" style={{ marginTop: 8 }}>Overall Video Note</div>
                <textarea
                  rows={3}
                  value={videoOverallComment}
                  onChange={(e) => setVideoOverallComment(e.target.value)}
                  placeholder="General feedback on timing, feel, motion..."
                  style={{ padding: '7px 9px', fontSize: 12 }}
                />
                <p className="muted" style={{ fontSize: 11 }}>
                  Keys: <strong>Space</strong> play/pause · <strong>, / .</strong> step frame · <strong>I / O</strong> A-B loop · Click <strong>Annotate Frame</strong> to draw without losing comments.
                </p>
              </>
            )}
          </div>
          )}
        </div>

        {/* Bottom filmstrip for fast jumping across multi-image reviews */}
        {mediaList.length > 1 && !capturedFrame && (
          <div className="studio-filmstrip">
            {mediaList.map((m, i) => {
              const count = redlineCountByMediaId.get(m.id) || 0
              return (
                <button
                  key={m.id}
                  type="button"
                  className={`filmstrip-item ${i === index ? 'active' : ''}`}
                  onClick={() => i !== index && trySwitch(i)}
                  title={m.caption || m.filename}
                >
                  {m.thumb_url ? (
                    <img src={m.thumb_url} alt="" loading="lazy" />
                  ) : (
                    <div className="filmstrip-placeholder"><Film size={14} /></div>
                  )}
                  <span className="filmstrip-idx mono">{i + 1}</span>
                  {count > 0 && <span className="filmstrip-badge mono">{count}</span>}
                </button>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}

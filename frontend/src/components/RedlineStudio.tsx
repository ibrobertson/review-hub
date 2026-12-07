import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Camera,
  ChevronLeft,
  ChevronRight,
  Highlighter,
  MapPin,
  MousePointer,
  MoveUpRight,
  Pen,
  Play,
  Pause,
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
import type { MediaItem, VectorMark } from '../types'
import { api } from '../api'

type ToolId = 'inspect' | 'pen' | 'highlight' | 'arrow' | 'box' | 'text' | 'pin'

interface VideoComment {
  t: number
  s: string
}

interface RedlineStudioProps {
  reviewId: string
  mediaList: MediaItem[]
  initialIndex: number
  onClose: () => void
  onSaved: (message: string) => void
}

function fmtTime(sec: number): string {
  const m = Math.floor(sec / 60)
  const s = sec - m * 60
  return `${m}:${s < 10 ? '0' : ''}${s.toFixed(1)}`
}

export function RedlineStudio({
  reviewId,
  mediaList,
  initialIndex,
  onClose,
  onSaved,
}: RedlineStudioProps) {
  const [index, setIndex] = useState(initialIndex)
  const item = mediaList[index]
  const isVideo = item?.kind === 'video'

  // Drawing state (shared for image mode AND paused-video frame annotation mode)
  const [tool, setTool] = useState<ToolId>('inspect')
  const [marks, setMarks] = useState<VectorMark[]>([])
  const [drawing, setDrawing] = useState(false)
  const [backdrop, setBackdrop] = useState<'dark' | 'gray' | 'light'>('dark')
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [panning, setPanning] = useState<{ sx: number; sy: number; ox: number; oy: number } | null>(null)
  const [overallComment, setOverallComment] = useState('')
  const [pendingText, setPendingText] = useState<{ x: number; y: number; value: string } | null>(null)
  const [saving, setSaving] = useState(false)

  // Video state
  const videoRef = useRef<HTMLVideoElement>(null)
  const [rate, setRate] = useState(1)
  const [paused, setPaused] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [videoComments, setVideoComments] = useState<VideoComment[]>([])
  const [commentInput, setCommentInput] = useState('')
  const [capturedFrame, setCapturedFrame] = useState<{ dataUrl: string; time: number; w: number; h: number } | null>(null)

  const imgRef = useRef<HTMLImageElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [canvasSize, setCanvasSize] = useState({ w: 1200, h: 800 })

  const activeCanvasMode = !isVideo || capturedFrame !== null
  const isDirty = marks.length > 0 || overallComment.trim() !== '' || videoComments.length > 0

  const resetForItem = useCallback(() => {
    setTool('inspect')
    setMarks([])
    setDrawing(false)
    setZoom(1)
    setPan({ x: 0, y: 0 })
    setOverallComment('')
    setPendingText(null)
    setVideoComments([])
    setCommentInput('')
    setCapturedFrame(null)
    setRate(1)
    setCurrentTime(0)
  }, [])

  const trySwitch = useCallback(
    (nextIdx: number) => {
      if (isDirty && !window.confirm('You have unsaved marks or comments. Switch without saving?')) return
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

  // Draw vector marks onto overlay canvas whenever marks or canvasSize change
  useEffect(() => {
    const c = canvasRef.current
    if (!c || !activeCanvasMode) return
    const ctx = c.getContext('2d')
    if (!ctx) return
    const w = c.width
    const h = c.height
    ctx.clearRect(0, 0, w, h)

    const strokeW = Math.max(3, Math.round(w / 260))
    const fontSz = Math.max(16, Math.round(w / 50))
    const pinR = Math.max(14, Math.round(w / 68))
    let pinCount = 0

    for (const m of marks) {
      const pts = m.points.map((p) => ({ x: p.x * w, y: p.y * h }))
      if (!pts.length) continue
      ctx.save()
      ctx.lineCap = 'round'
      ctx.lineJoin = 'round'

      if (m.tool === 'pen') {
        ctx.strokeStyle = '#e5534b'
        ctx.lineWidth = strokeW
        ctx.beginPath()
        pts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)))
        ctx.stroke()
      } else if (m.tool === 'highlight') {
        ctx.strokeStyle = 'rgba(253, 216, 53, 0.55)'
        ctx.lineWidth = strokeW * 4
        ctx.beginPath()
        pts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)))
        ctx.stroke()
      } else if (m.tool === 'box' && pts.length >= 2) {
        const a = pts[0]
        const b = pts[pts.length - 1]
        ctx.strokeStyle = '#e5534b'
        ctx.lineWidth = strokeW
        ctx.strokeRect(Math.min(a.x, b.x), Math.min(a.y, b.y), Math.abs(b.x - a.x), Math.abs(b.y - a.y))
      } else if (m.tool === 'arrow' && pts.length >= 2) {
        const a = pts[0]
        const b = pts[pts.length - 1]
        ctx.strokeStyle = '#e5534b'
        ctx.fillStyle = '#e5534b'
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
        ctx.font = `600 ${fontSz}px system-ui, sans-serif`
        const tw = ctx.measureText(m.text).width
        const pad = 6
        ctx.fillStyle = 'rgba(255,255,255,0.94)'
        ctx.fillRect(pts[0].x - pad, pts[0].y - fontSz, tw + pad * 2, fontSz * 1.32)
        ctx.strokeStyle = '#e5534b'
        ctx.lineWidth = 2
        ctx.strokeRect(pts[0].x - pad, pts[0].y - fontSz, tw + pad * 2, fontSz * 1.32)
        ctx.fillStyle = '#b71c1c'
        ctx.fillText(m.text, pts[0].x, pts[0].y + fontSz * 0.08)
      } else if (m.tool === 'pin') {
        pinCount += 1
        const p = pts[0]
        ctx.beginPath()
        ctx.arc(p.x, p.y, pinR, 0, Math.PI * 2)
        ctx.fillStyle = '#e95420'
        ctx.fill()
        ctx.lineWidth = 2.5
        ctx.strokeStyle = '#ffffff'
        ctx.stroke()
        ctx.fillStyle = '#ffffff'
        ctx.font = `700 ${Math.round(pinR * 1.05)}px system-ui, sans-serif`
        ctx.textAlign = 'center'
        ctx.textBaseline = 'middle'
        ctx.fillText(String(pinCount), p.x, p.y + 1)
      }
      ctx.restore()
    }
  }, [marks, canvasSize, activeCanvasMode])

  // Keyboard shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement
      if (['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName)) return
      if (e.key === 'Escape') {
        e.preventDefault()
        tryClose()
      } else if (activeCanvasMode) {
        const map: Record<string, ToolId> = {
          v: 'inspect',
          d: 'pen',
          h: 'highlight',
          a: 'arrow',
          r: 'box',
          t: 'text',
          c: 'pin',
        }
        const nextTool = map[e.key.toLowerCase()]
        if (nextTool) setTool(nextTool)
        else if (e.key === 'ArrowLeft' && mediaList.length > 1) trySwitch(index - 1)
        else if (e.key === 'ArrowRight' && mediaList.length > 1) trySwitch(index + 1)
      } else if (isVideo && videoRef.current) {
        if (e.key === ' ') {
          e.preventDefault()
          if (videoRef.current.paused) videoRef.current.play()
          else videoRef.current.pause()
        } else if (e.key === ',' || e.key === '.') {
          e.preventDefault()
          videoRef.current.pause()
          videoRef.current.currentTime = Math.max(0, videoRef.current.currentTime + (e.key === ',' ? -1 : 1) / 30)
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [activeCanvasMode, isVideo, index, mediaList.length, tryClose, trySwitch])

  const getNormPoint = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    return {
      x: Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)),
      y: Math.max(0, Math.min(1, (e.clientY - r.top) / r.height)),
    }
  }

  const onPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (tool === 'inspect') {
      if (zoom > 1) {
        setPanning({ sx: e.clientX, sy: e.clientY, ox: pan.x, oy: pan.y })
      }
      return
    }
    const pt = getNormPoint(e)
    if (tool === 'text') {
      setPendingText({ x: pt.x, y: pt.y, value: '' })
      return
    }
    if (tool === 'pin') {
      setMarks((prev) => [...prev, { tool: 'pin', points: [pt], text: '' }])
      return
    }
    e.currentTarget.setPointerCapture(e.pointerId)
    setDrawing(true)
    setMarks((prev) => [...prev, { tool, points: [pt] }])
  }

  const onPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (panning) {
      setPan({ x: panning.ox + (e.clientX - panning.sx), y: panning.oy + (e.clientY - panning.sy) })
      return
    }
    if (!drawing) return
    const pt = getNormPoint(e)
    setMarks((prev) =>
      prev.map((m, i) => {
        if (i !== prev.length - 1) return m
        if (m.tool === 'arrow' || m.tool === 'box') {
          return { ...m, points: [m.points[0], pt] }
        }
        return { ...m, points: [...m.points, pt] }
      }),
    )
  }

  const onPointerUp = () => {
    setDrawing(false)
    setPanning(null)
  }

  const commitText = () => {
    if (pendingText && pendingText.value.trim()) {
      setMarks((prev) => [
        ...prev,
        { tool: 'text', points: [{ x: pendingText.x, y: pendingText.y }], text: pendingText.value.trim() },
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
    ctx.drawImage(v, 0, 0, off.width, off.height)
    const dataUrl = off.toDataURL('image/png')
    setCapturedFrame({ dataUrl, time: v.currentTime, w: off.width, h: off.height })
    setCanvasSize({ w: off.width, h: off.height })
    setMarks([])
    setTool('pen')
  }

  const addVideoComment = () => {
    const text = commentInput.trim()
    if (!text) return
    const t = videoRef.current ? videoRef.current.currentTime : currentTime
    setVideoComments((prev) => [...prev, { t, s: text }].sort((a, b) => a.t - b.t))
    setCommentInput('')
  }

  const handleSave = async () => {
    if (!item || saving) return
    setSaving(true)
    try {
      if (isVideo && !capturedFrame) {
        if (!videoComments.length && !overallComment.trim()) return
        await api.createRedline(reviewId, {
          media_id: item.id,
          media_filename: item.filename,
          kind: 'video_comments',
          timestamp_sec: videoComments[0]?.t ?? currentTime,
          annotations: videoComments.map((c) => ({ t: c.t, s: c.s })),
          overall_comment: overallComment.trim(),
        })
        setVideoComments([])
        setOverallComment('')
        onSaved('Saved video comments')
        onClose()
      } else {
        if (!marks.length && !overallComment.trim()) return
        await api.createRedline(reviewId, {
          media_id: item.id,
          media_filename: item.filename,
          kind: capturedFrame ? 'video_frame_redline' : 'image_redline',
          timestamp_sec: capturedFrame ? capturedFrame.time : null,
          annotations: marks as unknown as Array<Record<string, unknown>>,
          overall_comment: overallComment.trim(),
          frame_data_url: capturedFrame ? capturedFrame.dataUrl : null,
        })
        setMarks([])
        setOverallComment('')
        onSaved(capturedFrame ? `Saved annotated frame @ ${fmtTime(capturedFrame.time)}` : 'Saved redline PNG')
        onClose()
      }
    } catch (ex) {
      alert(`Save failed: ${ex}`)
    } finally {
      setSaving(false)
    }
  }

  if (!item) return null

  const pinEntries = marks
    .map((m, idx) => ({ mark: m, markIndex: idx }))
    .filter((x) => x.mark.tool === 'pin')

  const stageBg = backdrop === 'dark' ? '#141517' : backdrop === 'gray' ? '#7a7a7a' : '#f5f3ee'

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Redline and Media Studio">
      <div className="studio">
        {/* Top bar */}
        <div className="studio-bar">
          <strong style={{ marginRight: 8, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 460 }}>
            {item.caption || item.filename}
          </strong>
          <span className="pill mono">{index + 1} / {mediaList.length}</span>
          {capturedFrame && (
            <span className="pill amber mono">Frame @ {fmtTime(capturedFrame.time)}</span>
          )}
          {mediaList.length > 1 && (
            <>
              <button className="btn sm" onClick={() => trySwitch(index - 1)} title="Previous (←)">
                <ChevronLeft size={14} />
              </button>
              <button className="btn sm" onClick={() => trySwitch(index + 1)} title="Next (→)">
                <ChevronRight size={14} />
              </button>
            </>
          )}
          <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, alignItems: 'center' }}>
            {activeCanvasMode && (
              <>
                <button className="btn sm" onClick={() => setZoom((z) => Math.max(0.5, +(z - 0.25).toFixed(2)))} title="Zoom out">
                  <ZoomOut size={13} />
                </button>
                <span className="mono muted" style={{ fontSize: 11 }}>{Math.round(zoom * 100)}%</span>
                <button className="btn sm" onClick={() => setZoom((z) => Math.min(4, +(z + 0.25).toFixed(2)))} title="Zoom in">
                  <ZoomIn size={13} />
                </button>
                <button className="btn sm" onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }) }} title="Reset view">
                  <RotateCcw size={13} />
                </button>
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
            <button className="btn ghost sm" onClick={tryClose} title="Close (Esc)">
              <X size={16} />
            </button>
          </div>
        </div>

        {/* Tools bar */}
        <div className="studio-bar" style={{ background: '#191b1e' }}>
          {activeCanvasMode ? (
            <>
              {([
                ['inspect', 'Inspect (V)', MousePointer],
                ['pen', 'Pen (D)', Pen],
                ['highlight', 'Highlight (H)', Highlighter],
                ['arrow', 'Arrow (A)', MoveUpRight],
                ['box', 'Box (R)', Square],
                ['text', 'Text (T)', Type],
                ['pin', 'Pin (C)', MapPin],
              ] as const).map(([id, label, Icon]) => (
                <button
                  key={id}
                  className={`btn sm ${tool === id ? 'primary' : ''}`}
                  onClick={() => setTool(id)}
                >
                  <Icon size={13} /> {label}
                </button>
              ))}
              <button className="btn sm" disabled={!marks.length} onClick={() => setMarks((m) => m.slice(0, -1))}>
                <Undo2 size={13} /> Undo
              </button>
              <button className="btn sm" disabled={!marks.length} onClick={() => setMarks([])}>
                <Trash2 size={13} /> Clear
              </button>
              {capturedFrame && (
                <button className="btn sm" onClick={() => { setCapturedFrame(null); setMarks([]) }}>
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
                  if (v.paused) v.play()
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
                title="Back 1 frame (,)"
                onClick={() => {
                  if (!videoRef.current) return
                  videoRef.current.pause()
                  videoRef.current.currentTime = Math.max(0, videoRef.current.currentTime - 1 / 30)
                }}
              >
                <SkipBack size={13} />
              </button>
              <button
                className="btn sm"
                title="Forward 1 frame (.)"
                onClick={() => {
                  if (!videoRef.current) return
                  videoRef.current.pause()
                  videoRef.current.currentTime += 1 / 30
                }}
              >
                <SkipForward size={13} />
              </button>
              <span className="pill mono">{fmtTime(currentTime)}</span>
              <button className="btn sm amber" onClick={captureVideoFrame}>
                <Camera size={13} /> Annotate Current Frame
              </button>
            </>
          )}

          <button
            className="btn sm success"
            style={{ marginLeft: 'auto' }}
            disabled={saving || !isDirty}
            onClick={handleSave}
          >
            <Save size={13} /> {saving ? 'Saving…' : isVideo && !capturedFrame ? 'Save Video Comments' : 'Save Redline'}
          </button>
        </div>

        {/* Main stage + side panel */}
        <div className="studio-body">
          <div
            className="studio-stage"
            style={{ background: stageBg }}
            onWheel={(e) => {
              if (!activeCanvasMode) return
              e.preventDefault()
              const delta = e.deltaY < 0 ? 0.15 : -0.15
              setZoom((z) => Math.max(0.5, Math.min(4, +(z + delta).toFixed(2))))
            }}
          >
            {activeCanvasMode ? (
              <div
                className="canvas-wrap"
                style={{ transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})` }}
              >
                <img
                  ref={imgRef}
                  src={capturedFrame ? capturedFrame.dataUrl : item.url}
                  alt={item.caption || item.filename}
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
                      tool === 'inspect'
                        ? zoom > 1
                          ? 'grab'
                          : 'default'
                        : tool === 'text'
                          ? 'text'
                          : 'crosshair',
                  }}
                  onPointerDown={onPointerDown}
                  onPointerMove={onPointerMove}
                  onPointerUp={onPointerUp}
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
                        border: '2px solid #e5534b',
                        background: '#fff',
                        color: '#b71c1c',
                        fontWeight: 600,
                        minWidth: 160,
                      }}
                    />
                  </div>
                )}
              </div>
            ) : (
              <video
                ref={videoRef}
                className="studio-video"
                src={item.url}
                controls
                loop
                playsInline
                onPlay={() => setPaused(false)}
                onPause={() => setPaused(true)}
                onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
              />
            )}
          </div>

          {/* Right comments & pins rail */}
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
                <div className="eyebrow" style={{ marginTop: 6 }}>
                  Pin Comments ({pinEntries.length})
                </div>
                {pinEntries.length === 0 ? (
                  <p className="muted" style={{ fontSize: 11.5 }}>
                    Select <strong>Pin (C)</strong> and click the image to drop numbered callouts linked to comments here.
                  </p>
                ) : (
                  pinEntries.map(({ mark, markIndex }, idx) => (
                    <div className="pin-item" key={markIndex}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                        <span className="pin-badge">{idx + 1}</span>
                        <span className="muted mono" style={{ fontSize: 10.5 }}>Pin #{idx + 1}</span>
                        <button
                          className="btn ghost sm"
                          style={{ marginLeft: 'auto' }}
                          onClick={() => setMarks((prev) => prev.filter((_, i) => i !== markIndex))}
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
                          setMarks((prev) =>
                            prev.map((m, i) => (i === markIndex ? { ...m, text: e.target.value } : m)),
                          )
                        }
                        style={{ padding: '6px 8px', fontSize: 12 }}
                      />
                    </div>
                  ))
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
                  value={overallComment}
                  onChange={(e) => setOverallComment(e.target.value)}
                  placeholder="General feedback on timing, feel, motion..."
                  style={{ padding: '7px 9px', fontSize: 12 }}
                />
                <p className="muted" style={{ fontSize: 11 }}>
                  Tip: Click <strong>Annotate Current Frame</strong> to draw redlines directly onto the paused frame.
                </p>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

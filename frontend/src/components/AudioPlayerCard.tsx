import { useEffect, useRef, useState } from 'react'
import { AudioWaveform, Download, MessageSquarePlus, Pause, Play, Repeat, Save, Trash2 } from 'lucide-react'
import type { MediaItem } from '../types'
import { api } from '../api'
import { errorMessage } from '../utils'

function fmtTime(sec: number): string {
  const tenths = Math.round(Math.max(0, sec || 0) * 10)
  const m = Math.floor(tenths / 600)
  const s = (tenths % 600) / 10
  return `${m}:${s < 10 ? '0' : ''}${s.toFixed(1)}`
}

interface AudioPlayerCardProps {
  reviewId: string
  media: MediaItem
  /** The sound's spectrogram/waveform picture, if the review has one: shown only on request. */
  graph?: MediaItem
  canComment?: boolean
  authorName?: string
  onSaved: (msg: string) => void
}

export function AudioPlayerCard({
  reviewId,
  media,
  graph,
  canComment = true,
  authorName,
  onSaved,
}: AudioPlayerCardProps) {
  const audioRef = useRef<HTMLAudioElement>(null)
  const [playing, setPlaying] = useState(false)
  const [showGraph, setShowGraph] = useState(false)
  const [loop, setLoop] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [showNotes, setShowNotes] = useState(false)
  const [notes, setNotes] = useState<Array<{ t: number; s: string }>>([])
  const [noteInput, setNoteInput] = useState('')
  const [saving, setSaving] = useState(false)
  const [saveErr, setSaveErr] = useState('')

  useEffect(() => {
    setPlaying(false)
    setShowGraph(false)
    setCurrentTime(0)
    setShowNotes(false)
    setNotes([])
    setNoteInput('')
    setSaveErr('')
  }, [media.id])

  // Pause other audio players on the page when this one plays for clean A/B comparison
  useEffect(() => {
    const el = audioRef.current
    if (!el) return
    const onPlay = () => {
      document.querySelectorAll('audio').forEach((other) => {
        if (other !== el && !other.paused) other.pause()
      })
    }
    const onState = () => setPlaying(!el.paused)
    el.addEventListener('play', onPlay)
    el.addEventListener('play', onState)
    el.addEventListener('pause', onState)
    el.addEventListener('ended', onState)
    return () => {
      el.removeEventListener('play', onPlay)
      el.removeEventListener('play', onState)
      el.removeEventListener('pause', onState)
      el.removeEventListener('ended', onState)
    }
  }, [media.id])

  // One big button: play from the start (sound effects are short), or stop.
  const playFromStart = () => {
    const el = audioRef.current
    if (!el) return
    if (!el.paused) {
      el.pause()
      return
    }
    el.currentTime = 0
    el.play().catch(() => {})
  }

  const addNote = () => {
    const s = noteInput.trim()
    if (!s) return
    const t = audioRef.current ? audioRef.current.currentTime : currentTime
    setNotes((prev) => [...prev, { t, s }].sort((a, b) => a.t - b.t))
    setNoteInput('')
    setSaveErr('')
  }

  const saveNotes = async () => {
    if (!notes.length || saving) return
    setSaving(true)
    setSaveErr('')
    try {
      await api.createRedline(reviewId, {
        media_id: media.id,
        media_filename: media.filename,
        kind: 'audio_comments',
        timestamp_sec: notes[0]?.t ?? 0,
        annotations: notes.map((n) => ({ t: n.t, s: n.s })),
        overall_comment: '',
        author_name: authorName || undefined,
      })
      setNotes([])
      setShowNotes(false)
      onSaved(`Saved audio notes on ${media.filename}`)
    } catch (ex) {
      setSaveErr(errorMessage(ex, 'Could not save audio notes.'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="audio-card">
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <button
          type="button"
          className="audio-play"
          onClick={playFromStart}
          title={playing ? 'Stop' : 'Play from the start'}
          aria-label={playing ? `Stop ${media.filename}` : `Play ${media.filename}`}
        >
          {playing ? <Pause size={18} /> : <Play size={18} />}
        </button>
        <div style={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}>
          <strong>{media.caption || media.filename}</strong>
          <span className="muted mono" style={{ fontSize: 11 }}>{media.filename}</span>
        </div>
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 5, flexWrap: 'wrap' }}>
          {graph && (
            <button
              type="button"
              className={`btn sm ${showGraph ? 'selected' : 'ghost'}`}
              onClick={() => setShowGraph((g) => !g)}
              title={`Show the picture of this sound (${graph.filename})`}
            >
              <AudioWaveform size={12} /> Graph
            </button>
          )}
          <button
            type="button"
            className={`btn sm ${loop ? 'selected' : 'ghost'}`}
            onClick={() => setLoop((l) => !l)}
            title="Toggle loop for SFX auditioning"
          >
            <Repeat size={12} /> Loop
          </button>
          {canComment && (
            <button
              type="button"
              className={`btn sm ${showNotes ? 'selected' : 'ghost'}`}
              onClick={() => setShowNotes((s) => !s)}
              title="Add timestamped audio notes"
            >
              <MessageSquarePlus size={12} /> Notes {notes.length > 0 ? `(${notes.length})` : ''}
            </button>
          )}
          <a className="btn ghost sm" href={media.url} download={media.filename} title="Download audio">
            <Download size={12} />
          </a>
        </div>
      </div>

      <audio
        ref={audioRef}
        controls
        loop={loop}
        src={media.url}
        preload="metadata"
        onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
      />

      {graph && showGraph && (
        <a href={graph.url} target="_blank" rel="noreferrer" className="audio-graph" title="Open full size">
          <img src={graph.url} alt={graph.caption || graph.filename} loading="lazy" />
        </a>
      )}

      {canComment && showNotes && (
        <div className="audio-notes-box">
          <div style={{ display: 'flex', gap: 6 }}>
            <input
              type="text"
              value={noteInput}
              onChange={(e) => setNoteInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  addNote()
                }
              }}
              placeholder={`Audio note at ${fmtTime(currentTime)}…`}
              style={{ flex: 1, padding: '6px 8px', fontSize: 12 }}
            />
            <button type="button" className="btn sm primary" onClick={addNote}>Add</button>
          </div>
          {notes.map((n, idx) => (
            <div
              key={`${n.t}-${idx}`}
              className="vcomment-item"
              onClick={() => {
                if (audioRef.current) {
                  audioRef.current.currentTime = n.t
                  audioRef.current.play().catch(() => {})
                }
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <span className="pill amber mono">{fmtTime(n.t)}</span>
                <button
                  type="button"
                  className="btn ghost sm"
                  onClick={(e) => {
                    e.stopPropagation()
                    setNotes((prev) => prev.filter((_, i) => i !== idx))
                  }}
                >
                  <Trash2 size={11} />
                </button>
              </div>
              <div style={{ marginTop: 3 }}>{n.s}</div>
            </div>
          ))}
          {saveErr && (
            <div role="alert" style={{ color: 'var(--red)', fontSize: 12 }}>
              {saveErr}
            </div>
          )}
          {notes.length > 0 && (
            <button type="button" className="btn sm success" disabled={saving} onClick={saveNotes}>
              <Save size={12} /> {saving ? 'Saving…' : 'Save Audio Notes'}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

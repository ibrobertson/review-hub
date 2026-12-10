import { useEffect, useRef, useState } from 'react'
import { Download, MessageSquarePlus, Music, Repeat, Save, Trash2 } from 'lucide-react'
import type { MediaItem } from '../types'
import { api } from '../api'

function fmtTime(sec: number): string {
  const safe = Math.max(0, sec || 0)
  const m = Math.floor(safe / 60)
  const s = safe - m * 60
  return `${m}:${s < 10 ? '0' : ''}${s.toFixed(1)}`
}

interface AudioPlayerCardProps {
  reviewId: string
  media: MediaItem
  onSaved: (msg: string) => void
}

export function AudioPlayerCard({ reviewId, media, onSaved }: AudioPlayerCardProps) {
  const audioRef = useRef<HTMLAudioElement>(null)
  const [loop, setLoop] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [showNotes, setShowNotes] = useState(false)
  const [notes, setNotes] = useState<Array<{ t: number; s: string }>>([])
  const [noteInput, setNoteInput] = useState('')
  const [saving, setSaving] = useState(false)

  // Pause other audio players on the page when this one plays for clean A/B comparison
  useEffect(() => {
    const el = audioRef.current
    if (!el) return
    const onPlay = () => {
      document.querySelectorAll('audio').forEach((other) => {
        if (other !== el && !other.paused) other.pause()
      })
    }
    el.addEventListener('play', onPlay)
    return () => el.removeEventListener('play', onPlay)
  }, [])

  const addNote = () => {
    const s = noteInput.trim()
    if (!s) return
    const t = audioRef.current ? audioRef.current.currentTime : currentTime
    setNotes((prev) => [...prev, { t, s }].sort((a, b) => a.t - b.t))
    setNoteInput('')
  }

  const saveNotes = async () => {
    if (!notes.length || saving) return
    setSaving(true)
    try {
      await api.createRedline(reviewId, {
        media_id: media.id,
        media_filename: media.filename,
        kind: 'audio_comments',
        timestamp_sec: notes[0]?.t ?? 0,
        annotations: notes.map((n) => ({ t: n.t, s: n.s })),
        overall_comment: '',
      })
      setNotes([])
      setShowNotes(false)
      onSaved(`Saved audio notes on ${media.filename}`)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="audio-card">
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <Music size={15} color="var(--orange)" />
        <strong>{media.caption || media.filename}</strong>
        <span className="muted mono" style={{ fontSize: 11 }}>{media.filename}</span>
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 5 }}>
          <button
            className={`btn sm ${loop ? 'selected' : 'ghost'}`}
            onClick={() => setLoop((l) => !l)}
            title="Toggle loop for SFX auditioning"
          >
            <Repeat size={12} /> Loop
          </button>
          <button
            className={`btn sm ${showNotes ? 'selected' : 'ghost'}`}
            onClick={() => setShowNotes((s) => !s)}
            title="Add timestamped audio notes"
          >
            <MessageSquarePlus size={12} /> Notes {notes.length > 0 ? `(${notes.length})` : ''}
          </button>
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

      {showNotes && (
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
            <button className="btn sm primary" onClick={addNote}>Add</button>
          </div>
          {notes.map((n, idx) => (
            <div
              key={idx}
              className="vcomment-item"
              onClick={() => {
                if (audioRef.current) {
                  audioRef.current.currentTime = n.t
                  audioRef.current.play()
                }
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <span className="pill amber mono">{fmtTime(n.t)}</span>
                <button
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
          {notes.length > 0 && (
            <button className="btn sm success" disabled={saving} onClick={saveNotes}>
              <Save size={12} /> {saving ? 'Saving…' : 'Save Audio Notes'}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

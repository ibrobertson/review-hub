import { Fragment, useState } from 'react'
import { Bot, MessageCircle, Send, Trash2 } from 'lucide-react'
import { api, formatRelativeTime } from '../api'
import type { ReplyItem, ReplyTargetType } from '../types'
import { errorMessage } from '../utils'

interface Props {
  targetType: ReplyTargetType
  targetId: string | number
  replies: ReplyItem[]
  /** Whether this viewer may write a reply here. */
  canReply: boolean
  /** The viewer owns the game: may delete any reply and send replies to agents. */
  isOwner: boolean
  /** Signed-in viewer's account id, to offer Delete on their own replies. */
  currentUserId?: number | null
  /** Name to sign replies with when the viewer is a guest on a share link. */
  guestName?: string
  /** Called after a reply is added, deleted or sent to agents, with a short message. */
  onChanged: (message: string) => void
  /** Start opened (otherwise only a "Reply" / "N replies" link shows). */
  defaultOpen?: boolean
}

const MENTION_RE = /(^|[^\w@.])@([a-z0-9][a-z0-9._-]{1,31})/gi

/** Highlights @mentions of people the server matched; other @words stay plain text. */
function ReplyBody({ text, mentions }: { text: string; mentions: string[] }) {
  const known = new Set(mentions.map((m) => m.toLowerCase()))
  const parts: React.ReactNode[] = []
  let last = 0
  for (const m of text.matchAll(MENTION_RE)) {
    const name = m[2].toLowerCase().replace(/[.-]+$/, '')
    if (!known.has(name)) continue
    const at = (m.index ?? 0) + m[1].length
    parts.push(text.slice(last, at))
    parts.push(
      <span key={at} className="mention">
        {text.slice(at, at + 1 + name.length)}
      </span>,
    )
    last = at + 1 + name.length
  }
  parts.push(text.slice(last))
  return (
    <div style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
      {parts.map((p, i) => (
        <Fragment key={i}>{p}</Fragment>
      ))}
    </div>
  )
}

export function ReplyThread({
  targetType,
  targetId,
  replies,
  canReply,
  isOwner,
  currentUserId,
  guestName = '',
  onChanged,
  defaultOpen = false,
}: Props) {
  const [open, setOpen] = useState(defaultOpen)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  if (!open) {
    if (replies.length === 0 && !canReply) return null
    return (
      <button type="button" className="btn ghost sm reply-toggle" onClick={() => setOpen(true)}>
        <MessageCircle size={12} />
        {replies.length === 0 ? 'Reply' : replies.length === 1 ? '1 reply' : `${replies.length} replies`}
      </button>
    )
  }

  const send = async () => {
    const body = text.trim()
    if (!body || busy) return
    setBusy(true)
    setErr('')
    try {
      await api.createReply({
        target_type: targetType,
        target_id: String(targetId),
        body,
        author_name: guestName || undefined,
      })
      setText('')
      onChanged('Reply posted')
    } catch (ex) {
      setErr(errorMessage(ex, 'Could not post the reply.'))
    } finally {
      setBusy(false)
    }
  }

  const handleForward = async (r: ReplyItem) => {
    if (busy) return
    setBusy(true)
    setErr('')
    try {
      await api.forwardReply(r.id)
      onChanged(`Sent ${r.author_name}'s reply to agent inbox`)
    } catch (ex) {
      setErr(errorMessage(ex, 'Could not forward the reply.'))
    } finally {
      setBusy(false)
    }
  }

  const handleDelete = async (r: ReplyItem) => {
    if (busy || !window.confirm('Delete this reply?')) return
    setBusy(true)
    setErr('')
    try {
      await api.deleteReply(r.id)
      onChanged('Reply deleted')
    } catch (ex) {
      setErr(errorMessage(ex, 'Could not delete the reply.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="reply-thread">
      {replies.map((r) => {
        const mine = currentUserId != null && r.author_user_id === currentUserId && r.author_role !== 'agent'
        return (
          <div className={`reply ${r.author_role}`} key={r.id}>
            <div className="reply-head">
              <strong>
                {r.author_role === 'agent' && <Bot size={11} style={{ verticalAlign: -1, marginRight: 3 }} />}
                {r.author_name}
              </strong>
              {r.author_role === 'owner' && <span className="pill green reply-tag">creator</span>}
              {r.author_role === 'agent' && <span className="pill blue reply-tag">agent</span>}
              {r.author_role === 'guest' && <span className="pill reply-tag">guest</span>}
              <span className="muted">{formatRelativeTime(r.created_at)}</span>
              {r.forwarded_at && (
                <span className="muted" title="Sent to the creator's agents">
                  · {r.collected_at ? `picked up by ${r.collected_by || 'agent'}` : 'sent to agent'}
                </span>
              )}
              <span style={{ marginLeft: 'auto', display: 'flex', gap: 2 }}>
                {isOwner && !r.forwarded_at && r.author_role !== 'owner' && r.author_role !== 'agent' && (
                  <button
                    type="button"
                    className="btn ghost sm"
                    title="Send this reply to your AI agents"
                    disabled={busy}
                    onClick={() => handleForward(r)}
                  >
                    <Send size={11} />
                  </button>
                )}
                {(isOwner || mine) && (
                  <button
                    type="button"
                    className="btn ghost sm"
                    title="Delete reply"
                    disabled={busy}
                    onClick={() => handleDelete(r)}
                  >
                    <Trash2 size={11} />
                  </button>
                )}
              </span>
            </div>
            <ReplyBody text={r.body} mentions={r.mentions} />
          </div>
        )
      })}

      {canReply ? (
        <div className="reply-compose">
          <textarea
            rows={2}
            value={text}
            maxLength={4000}
            placeholder="Reply… (@name to mention someone, Ctrl+Enter to send)"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              e.stopPropagation() // keep review keyboard shortcuts (J/K, 1-5) out of the reply box
              if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                e.preventDefault()
                send()
              }
            }}
          />
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {err && (
              <span role="alert" style={{ color: 'var(--red)', fontSize: 11.5 }}>
                {err}
              </span>
            )}
            <span style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
              <button type="button" className="btn ghost sm" onClick={() => setOpen(false)}>
                Hide
              </button>
              <button type="button" className="btn primary sm" onClick={send} disabled={busy || !text.trim()}>
                <Send size={11} /> {busy ? 'Sending…' : 'Reply'}
              </button>
            </span>
          </div>
        </div>
      ) : (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          {err && (
            <span role="alert" style={{ color: 'var(--red)', fontSize: 11.5 }}>
              {err}
            </span>
          )}
          <button type="button" className="btn ghost sm" onClick={() => setOpen(false)}>
            Hide
          </button>
        </div>
      )}
    </div>
  )
}

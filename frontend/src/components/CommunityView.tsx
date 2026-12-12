import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ExternalLink,
  Film,
  Gamepad2,
  Image as ImageIcon,
  Link2,
  Maximize2,
  MessageSquare,
  Pencil,
  Play,
  Plus,
  Send,
  Trash2,
  Upload,
  Users,
  X,
} from 'lucide-react'
import { api, formatBytes, formatRelativeTime } from '../api'
import type { AuthState, CommunityFeed, CommunityPost, ShareableMedia } from '../types'

const KIND_FILTERS: [string, string][] = [
  ['', 'Everything'],
  ['image', 'Screens'],
  ['video', 'Videos'],
  ['demo', 'Playable demos'],
  ['link', 'Links'],
]

const errText = (ex: unknown, fallback: string) =>
  ex instanceof Error ? ex.message.replace(/^\d{3}: /, '') : fallback

function coverOf(post: CommunityPost) {
  return post.files.find((f) => f.thumb_url) || null
}

export function CommunityView({
  auth,
  refreshKey,
  onCompose,
  onFlash,
}: {
  auth: AuthState
  refreshKey: number
  onCompose: () => void
  onFlash: (msg: string) => void
}) {
  const [kind, setKind] = useState('')
  const [author, setAuthor] = useState('')
  const [feed, setFeed] = useState<CommunityFeed | null>(null)
  const [more, setMore] = useState<CommunityPost[]>([])
  const [err, setErr] = useState('')
  const [openId, setOpenId] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const res = await api.listCommunity({ kind, author })
      setFeed(res)
      setMore([])
      setErr('')
    } catch (ex) {
      setErr(errText(ex, 'Could not load the Community Hub.'))
    }
  }, [kind, author])

  useEffect(() => {
    load()
  }, [load, refreshKey])

  const posts = [...(feed?.posts || []), ...more]
  const loadMore = async () => {
    const last = posts[posts.length - 1]
    if (!last) return
    const res = await api.listCommunity({ kind, author, before: last.created_at })
    setMore((m) => [...m, ...res.posts])
    setFeed((f) => (f ? { ...f, has_more: res.has_more } : f))
  }

  return (
    <>
      <div className="page-title">
        <div>
          <div className="eyebrow">EVERYONE / COMMUNITY</div>
          <h1>Community Hub</h1>
          <p className="subtitle">
            The latest screens, videos and playable demos from everyone on the hub, in one place. Share yours so
            nobody has to go looking.
          </p>
        </div>
        <button className="btn primary" onClick={onCompose}>
          <Plus size={14} /> Share something
        </button>
      </div>

      <div className="filters">
        {KIND_FILTERS.map(([k, label]) => (
          <button key={k || 'all'} className={`btn sm ${kind === k ? 'selected' : ''}`} onClick={() => setKind(k)}>
            {label}
          </button>
        ))}
        {author && (
          <button className="btn sm selected" onClick={() => setAuthor('')} title="Show everyone">
            @{author} <X size={11} />
          </button>
        )}
        {feed && feed.my_quota_bytes !== null && (
          <span className="muted mono" style={{ marginLeft: 'auto', fontSize: 11 }}>
            Your space: {formatBytes(feed.my_used_bytes)} / {formatBytes(feed.my_quota_bytes)}
          </span>
        )}
      </div>

      {err && <div className="community-error">{err}</div>}

      {!feed ? (
        <p className="muted">Loading…</p>
      ) : posts.length === 0 ? (
        <div className="panel community-empty">
          <Users size={22} />
          <div>
            <strong>Nothing here yet.</strong>
            <p className="muted" style={{ margin: '4px 0 0' }}>
              Share a screenshot, a clip or a playable web build of what you're working on.
            </p>
          </div>
          <button className="btn primary" onClick={onCompose}>
            <Plus size={14} /> Share something
          </button>
        </div>
      ) : (
        <div className="community-grid">
          {posts.map((p) => {
            const cover = coverOf(p)
            const hasDemo = p.files.some((f) => f.kind === 'demo')
            return (
              <button key={p.id} className="community-card" onClick={() => setOpenId(p.id)}>
                <div className="community-cover">
                  {cover ? (
                    <img src={cover.thumb_url} alt="" loading="lazy" />
                  ) : hasDemo ? (
                    <Gamepad2 size={34} />
                  ) : p.link_url ? (
                    <Link2 size={30} />
                  ) : (
                    <ImageIcon size={30} />
                  )}
                  <div className="community-badges">
                    {p.kinds.includes('demo') && (
                      <span className="pill green">
                        <Play size={10} /> Playable
                      </span>
                    )}
                    {p.kinds.includes('video') && (
                      <span className="pill blue">
                        <Film size={10} /> Video
                      </span>
                    )}
                    {p.files.length > 1 && <span className="pill">{p.files.length} files</span>}
                  </div>
                </div>
                <div className="community-card-body">
                  <div className="row-title">{p.title}</div>
                  <div className="row-meta">
                    <span
                      className="community-author"
                      onClick={(e) => {
                        e.stopPropagation()
                        if (p.author_username) setAuthor(p.author_username)
                      }}
                    >
                      {p.author_name}
                    </span>
                    {p.game && <span>· {p.game}</span>}
                    <span>· {formatRelativeTime(p.created_at)}</span>
                    {p.comment_count > 0 && (
                      <span style={{ marginLeft: 'auto', display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                        <MessageSquare size={11} /> {p.comment_count}
                      </span>
                    )}
                  </div>
                </div>
              </button>
            )
          })}
        </div>
      )}
      {feed?.has_more && (
        <div style={{ display: 'flex', justifyContent: 'center', marginTop: 16 }}>
          <button className="btn" onClick={loadMore}>
            Show older posts
          </button>
        </div>
      )}

      {openId && (
        <PostViewer
          postId={openId}
          auth={auth}
          refreshKey={refreshKey}
          onClose={() => setOpenId(null)}
          onChanged={load}
          onFlash={onFlash}
        />
      )}
    </>
  )
}

function DemoPlayer({ url, filename }: { url: string; filename: string }) {
  const [playing, setPlaying] = useState(false)
  const frame = useRef<HTMLIFrameElement>(null)
  if (!playing) {
    return (
      <div className="demo-start">
        <Gamepad2 size={30} />
        <div style={{ fontWeight: 600 }}>{filename}</div>
        <button className="btn primary" onClick={() => setPlaying(true)}>
          <Play size={14} /> Play demo
        </button>
        <span className="muted" style={{ fontSize: 11 }}>
          Runs in a sandbox. Click inside the game to give it the keyboard and mouse.
        </span>
      </div>
    )
  }
  return (
    <div className="demo-wrap">
      <iframe
        ref={frame}
        src={url}
        title={filename}
        sandbox="allow-scripts allow-pointer-lock allow-downloads"
        allow="fullscreen; gamepad; autoplay"
        allowFullScreen
      />
      <div className="demo-bar">
        <button className="btn sm" onClick={() => frame.current?.requestFullscreen?.()}>
          <Maximize2 size={12} /> Fullscreen
        </button>
        <a className="btn sm" href={url} target="_blank" rel="noopener noreferrer">
          <ExternalLink size={12} /> Open in new tab
        </a>
        <button className="btn sm ghost" onClick={() => setPlaying(false)} style={{ marginLeft: 'auto' }}>
          Stop
        </button>
      </div>
    </div>
  )
}

function PostViewer({
  postId,
  auth,
  refreshKey,
  onClose,
  onChanged,
  onFlash,
}: {
  postId: string
  auth: AuthState
  refreshKey: number
  onClose: () => void
  onChanged: () => void
  onFlash: (msg: string) => void
}) {
  const [post, setPost] = useState<CommunityPost | null>(null)
  const [err, setErr] = useState('')
  const [comment, setComment] = useState('')
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState({ title: '', body: '', game: '', link_url: '' })
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api
      .getCommunityPost(postId)
      .then((r) => setPost(r.post))
      .catch((ex) => setErr(errText(ex, 'Could not load the post.')))
  }, [postId, refreshKey])

  const send = async () => {
    if (!comment.trim()) return
    setBusy(true)
    try {
      const r = await api.addCommunityComment(postId, comment)
      setPost(r.post)
      setComment('')
      onChanged()
    } catch (ex) {
      setErr(errText(ex, 'Could not post the comment.'))
    } finally {
      setBusy(false)
    }
  }

  const save = async () => {
    setBusy(true)
    try {
      const r = await api.updateCommunityPost(postId, draft)
      setPost(r.post)
      setEditing(false)
      onChanged()
    } catch (ex) {
      setErr(errText(ex, 'Could not save.'))
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!post || !window.confirm(`Delete "${post.title}" and its files?`)) return
    await api.deleteCommunityPost(postId)
    onFlash('Post deleted')
    onChanged()
    onClose()
  }

  return (
    <div className="modal-backdrop" onClick={onClose} role="dialog" aria-modal="true" aria-label="Community post">
      <div className="modal community-viewer" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {post?.title || 'Loading…'}
          </span>
          <span style={{ display: 'flex', gap: 6 }}>
            {post?.can_edit && !editing && (
              <>
                <button
                  className="btn ghost sm"
                  title="Edit"
                  onClick={() => {
                    setDraft({ title: post.title, body: post.body, game: post.game, link_url: post.link_url })
                    setEditing(true)
                  }}
                >
                  <Pencil size={13} />
                </button>
                <button className="btn ghost sm" title="Delete" onClick={remove}>
                  <Trash2 size={13} />
                </button>
              </>
            )}
            <button className="btn ghost sm" onClick={onClose} aria-label="Close">
              <X size={15} />
            </button>
          </span>
        </div>
        <div className="modal-body">
          {err && <div className="community-error">{err}</div>}
          {post && (
            <>
              <div className="row-meta">
                <strong style={{ color: 'var(--text)' }}>{post.author_name}</strong>
                {post.via_agent && <span className="pill">via {post.via_agent}</span>}
                {post.game && <span>· {post.game}</span>}
                <span>· {formatRelativeTime(post.created_at)}</span>
              </div>

              {editing ? (
                <div style={{ display: 'grid', gap: 10 }}>
                  <label>
                    Title
                    <input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
                  </label>
                  <label>
                    Game
                    <input value={draft.game} onChange={(e) => setDraft({ ...draft, game: e.target.value })} />
                  </label>
                  <label>
                    Description
                    <textarea rows={4} value={draft.body} onChange={(e) => setDraft({ ...draft, body: e.target.value })} />
                  </label>
                  <label>
                    Link
                    <input
                      value={draft.link_url}
                      placeholder="https://…"
                      onChange={(e) => setDraft({ ...draft, link_url: e.target.value })}
                    />
                  </label>
                  <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                    <button className="btn ghost" onClick={() => setEditing(false)}>
                      Cancel
                    </button>
                    <button className="btn primary" onClick={save} disabled={busy}>
                      Save
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  {post.body && <p className="community-body">{post.body}</p>}
                  {post.link_url && (
                    <a className="community-link" href={post.link_url} target="_blank" rel="noopener noreferrer">
                      <ExternalLink size={13} /> {post.link_url}
                    </a>
                  )}
                </>
              )}

              <div className="community-media">
                {post.files.map((f) =>
                  f.kind === 'demo' && f.demo_url ? (
                    <DemoPlayer key={f.id} url={f.demo_url} filename={f.filename} />
                  ) : f.kind === 'video' ? (
                    <video key={f.id} src={f.url} controls preload="metadata" poster={f.thumb_url || undefined} />
                  ) : (
                    <a key={f.id} href={f.url} target="_blank" rel="noopener noreferrer" title="Open full size">
                      <img src={f.url} alt={f.filename} loading="lazy" />
                    </a>
                  ),
                )}
              </div>

              <div className="community-comments">
                <div className="eyebrow">Comments ({post.comments?.length || 0})</div>
                {(post.comments || []).map((c) => (
                  <div key={c.id} className="community-comment">
                    <div className="row-meta">
                      <strong style={{ color: 'var(--text)' }}>{c.author_name}</strong>
                      <span>{formatRelativeTime(c.created_at)}</span>
                      {c.can_delete && (
                        <button
                          className="btn ghost sm"
                          style={{ marginLeft: 'auto', padding: '0 4px' }}
                          title="Delete comment"
                          onClick={async () => {
                            const r = await api.deleteCommunityComment(c.id)
                            setPost(r.post)
                            onChanged()
                          }}
                        >
                          <Trash2 size={11} />
                        </button>
                      )}
                    </div>
                    <div className="community-body">{c.body}</div>
                  </div>
                ))}
                {auth.user && (
                  <div style={{ display: 'flex', gap: 8 }}>
                    <input
                      value={comment}
                      placeholder="Say something nice (or useful)…"
                      onChange={(e) => setComment(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && !e.shiftKey) {
                          e.preventDefault()
                          send()
                        }
                      }}
                      style={{ flex: 1 }}
                    />
                    <button className="btn primary sm" onClick={send} disabled={busy || !comment.trim()}>
                      <Send size={12} />
                    </button>
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}

export function CommunityComposer({
  open,
  myGames,
  seed,
  onClose,
  onPosted,
}: {
  open: boolean
  myGames: string[]
  seed?: { title?: string; game?: string; reviewMedia?: ShareableMedia[] }
  onClose: () => void
  onPosted: (post: CommunityPost) => void
}) {
  const [title, setTitle] = useState('')
  const [game, setGame] = useState('')
  const [body, setBody] = useState('')
  const [link, setLink] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [picked, setPicked] = useState<number[]>([])
  const [progress, setProgress] = useState<number | null>(null)
  const [err, setErr] = useState('')

  useEffect(() => {
    if (!open) return
    setTitle(seed?.title || '')
    setGame(seed?.game || '')
    setBody('')
    setLink('')
    setFiles([])
    setPicked((seed?.reviewMedia || []).map((m) => m.id))
    setProgress(null)
    setErr('')
  }, [open, seed])

  if (!open) return null

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErr('')
    if (!title.trim()) return setErr('Give it a title.')
    if (files.length === 0 && picked.length === 0 && !link.trim()) {
      return setErr('Add a screenshot, video, demo zip or link.')
    }
    setProgress(0)
    try {
      const r = await api.createCommunityPost(
        { title, body, game, link_url: link, review_media_ids: picked },
        files,
        setProgress,
      )
      onPosted(r.post)
    } catch (ex) {
      setErr(errText(ex, 'Could not post.'))
      setProgress(null)
    }
  }

  const busy = progress !== null
  return (
    <div className="modal-backdrop" onClick={busy ? undefined : onClose} role="dialog" aria-modal="true" aria-label="Share to Community Hub">
      <form className="modal" style={{ width: 'min(600px, 100%)' }} onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <div className="modal-head">
          <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Users size={15} color="var(--orange)" /> Share to the Community Hub
          </span>
          <button type="button" className="btn ghost sm" onClick={onClose} disabled={busy} aria-label="Close">
            <X size={15} />
          </button>
        </div>
        <div className="modal-body">
          <label>
            Title
            <input autoFocus value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Trout jumping at dusk" />
          </label>
          <div className="modal-grid-2">
            <label>
              Game
              <input list="community-games" value={game} onChange={(e) => setGame(e.target.value)} placeholder="Optional" />
              <datalist id="community-games">
                {myGames.map((g) => (
                  <option key={g} value={g} />
                ))}
              </datalist>
            </label>
            <label>
              Link
              <input value={link} onChange={(e) => setLink(e.target.value)} placeholder="Optional, e.g. itch.io page" />
            </label>
          </div>
          <label>
            Description
            <textarea rows={3} value={body} onChange={(e) => setBody(e.target.value)} placeholder="What's new, what to try, what you'd like feedback on" />
          </label>

          {seed?.reviewMedia && seed.reviewMedia.length > 0 && (
            <div>
              <div className="eyebrow" style={{ marginBottom: 6 }}>From this review</div>
              <div className="community-pick">
                {seed.reviewMedia.map((m) => {
                  const on = picked.includes(m.id)
                  return (
                    <button
                      type="button"
                      key={m.id}
                      className={`community-pick-item ${on ? 'on' : ''}`}
                      onClick={() => setPicked((p) => (on ? p.filter((x) => x !== m.id) : [...p, m.id]))}
                      title={m.filename}
                    >
                      {m.thumb_url ? <img src={m.thumb_url} alt="" /> : <Film size={18} />}
                      <span>{on ? '✓' : ''}</span>
                    </button>
                  )
                })}
              </div>
            </div>
          )}

          <label className="community-drop">
            <Upload size={16} />
            <span>
              {files.length
                ? files.map((f) => `${f.name} (${formatBytes(f.size)})`).join(', ')
                : 'Add screenshots (png, jpg, gif, webp), videos (mp4, webm, mov) or a playable web demo (.zip)'}
            </span>
            <input
              type="file"
              multiple
              accept="image/png,image/jpeg,image/gif,image/webp,video/mp4,video/webm,video/quicktime,.m4v,.zip,application/zip"
              onChange={(e) => setFiles(Array.from(e.target.files || []))}
              style={{ display: 'none' }}
            />
          </label>
          <p className="muted" style={{ fontSize: 11, margin: 0 }}>
            Playable demo: zip the folder your HTML5 export made (for Godot: Web export with Thread Support off). It must
            contain an index.html.
          </p>
          {err && <div className="community-error">{err}</div>}
          {busy && (
            <div className="progress-track" style={{ height: 5 }}>
              <div className="progress-fill" style={{ width: `${progress}%` }} />
            </div>
          )}
        </div>
        <div className="modal-actions">
          <button type="button" className="btn ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" className="btn primary" disabled={busy}>
            {busy ? (progress! < 100 ? `Uploading ${progress}%` : 'Processing…') : 'Share'}
          </button>
        </div>
      </form>
    </div>
  )
}

import { useCallback, useEffect, useRef, useState } from 'react'
import { Check, ClipboardCopy, Link2, Share2, Trash2, UserPlus, X } from 'lucide-react'
import type { DirectoryUser, ShareLinkRecord } from '../types'
import { api, formatRelativeTime } from '../api'
import { copyTextToClipboard, errorMessage } from '../utils'

interface ShareModalProps {
  open: boolean
  projectSlug: string
  reviewId: string
  reviewTitle: string
  threadKey: string
  onClose: () => void
  onChanged?: (msg: string) => void
}

export function ShareModal({
  open,
  projectSlug,
  reviewId,
  reviewTitle,
  threadKey,
  onClose,
  onChanged,
}: ShareModalProps) {
  const [scopeType, setScopeType] = useState<'review' | 'thread' | 'project'>(threadKey ? 'thread' : 'review')
  const [permission, setPermission] = useState<'commenter' | 'viewer'>('commenter')
  const [label, setLabel] = useState('')
  const [expiresDays, setExpiresDays] = useState<string>('7')
  const [shares, setShares] = useState<ShareLinkRecord[]>([])
  const [friends, setFriends] = useState<DirectoryUser[]>([])
  const [grantUserId, setGrantUserId] = useState<string>('')
  const [grantPerm, setGrantPerm] = useState<'trusted' | 'commenter' | 'viewer'>('commenter')
  const [busy, setBusy] = useState(false)
  const [copiedId, setCopiedId] = useState<number | null>(null)
  const [err, setErr] = useState('')
  const copyTimerRef = useRef<number | null>(null)

  const loadData = useCallback(async () => {
    try {
      const [sRes, uRes] = await Promise.all([
        api.listShares({ review_id: reviewId }),
        api.listDirectoryUsers(),
      ])
      setShares(sRes.shares)
      const friendList = uRes.users
      setFriends(friendList)
      if (friendList.length > 0) {
        setGrantUserId((cur) => cur || String(friendList[0].id))
      }
    } catch (ex) {
      setErr(errorMessage(ex, 'Failed to load sharing settings.'))
    }
  }, [reviewId])

  useEffect(() => {
    if (open) {
      setScopeType(threadKey ? 'thread' : 'review')
      setErr('')
      loadData()
    }
  }, [open, threadKey, loadData])

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current)
    }
  }, [])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, busy, onClose])

  if (!open) return null

  const scopeValue = scopeType === 'project' ? projectSlug : scopeType === 'thread' ? threadKey : reviewId

  const markCopied = (id: number) => {
    setCopiedId(id)
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current)
    copyTimerRef.current = window.setTimeout(() => setCopiedId((cur) => (cur === id ? null : cur)), 2000)
  }

  const createLink = async (e: React.FormEvent) => {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    setErr('')
    try {
      const res = await api.createShare({
        label: label.trim() || `${reviewTitle} (${scopeType})`,
        scope_type: scopeType,
        project_slug: projectSlug,
        scope_value: scopeValue,
        permission,
        expires_in_days: expiresDays ? Number(expiresDays) : null,
      })
      const fullUrl = `${window.location.origin}${res.share.share_path}`
      const ok = await copyTextToClipboard(fullUrl)
      setLabel('')
      if (ok) markCopied(res.share.id)
      onChanged?.(ok ? 'Share link created & copied' : 'Share link created')
      await loadData()
    } catch (ex) {
      setErr(errorMessage(ex, 'Failed to create share link.'))
    } finally {
      setBusy(false)
    }
  }

  const grantFriend = async () => {
    if (!grantUserId || busy) return
    setBusy(true)
    setErr('')
    try {
      await api.addGrant(Number(grantUserId), {
        scope_type: scopeType,
        project_slug: projectSlug,
        scope_value: scopeValue,
        permission: grantPerm,
      })
      onChanged?.('Access granted to friend')
      await loadData()
    } catch (ex) {
      setErr(errorMessage(ex, 'Failed to grant access.'))
    } finally {
      setBusy(false)
    }
  }

  const copyShareUrl = async (s: ShareLinkRecord) => {
    const fullUrl = `${window.location.origin}${s.share_path}`
    const ok = await copyTextToClipboard(fullUrl)
    if (ok) {
      markCopied(s.id)
    } else {
      setErr('Could not copy to clipboard — copy the link manually.')
    }
  }

  const revokeShare = async (shareId: number) => {
    if (busy) return
    setBusy(true)
    setErr('')
    try {
      await api.revokeShare(shareId)
      onChanged?.('Share link revoked')
      await loadData()
    } catch (ex) {
      setErr(errorMessage(ex, 'Failed to revoke share link.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose} role="dialog" aria-modal="true" aria-label="Share Review">
      <div className="modal" style={{ width: 'min(620px, 100%)' }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Share2 size={15} color="var(--orange)" /> Share Review
          </span>
          <button type="button" className="btn ghost sm" onClick={onClose} aria-label="Close">
            <X size={15} />
          </button>
        </div>

        <div className="modal-body">
          <p className="muted" style={{ fontSize: 12 }}>
            Friends' comments &amp; redlines are <strong>advisory</strong>—tagged with their name for you to inspect, never triggering AI agents until you click <em>Send to Agent</em>.
          </p>

          {/* Create Share Link */}
          <form onSubmit={createLink} className="share-box">
            <div className="eyebrow" style={{ marginBottom: 8 }}>Create Secret Share Link</div>
            <div className="modal-grid-2">
              <label>
                Scope
                <select value={scopeType} onChange={(e) => setScopeType(e.target.value as 'review' | 'thread' | 'project')}>
                  <option value="review">This review only</option>
                  {threadKey && <option value="thread">Whole thread ({threadKey})</option>}
                  <option value="project">Entire project ({projectSlug})</option>
                </select>
              </label>
              <label>
                Permission
                <select value={permission} onChange={(e) => setPermission(e.target.value as 'commenter' | 'viewer')}>
                  <option value="commenter">Commenter (advisory notes &amp; redlines)</option>
                  <option value="viewer">Viewer (read-only showcase)</option>
                </select>
              </label>
              <label>
                Label (optional)
                <input
                  value={label}
                  onChange={(e) => setLabel(e.target.value)}
                  placeholder="e.g. For Alex — Grass Round 3"
                />
              </label>
              <label>
                Expires
                <select value={expiresDays} onChange={(e) => setExpiresDays(e.target.value)}>
                  <option value="1">24 hours</option>
                  <option value="7">7 days</option>
                  <option value="30">30 days</option>
                  <option value="">Never</option>
                </select>
              </label>
            </div>
            <button type="submit" className="btn primary sm" style={{ marginTop: 10 }} disabled={busy}>
              <Link2 size={13} /> {busy ? 'Creating…' : 'Create & Copy Share Link'}
            </button>
          </form>

          {/* Grant access to an existing Friend account */}
          {friends.length > 0 && (
            <div className="share-box">
              <div className="eyebrow" style={{ marginBottom: 8 }}>Or Grant Access to a Friend Account</div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <select value={grantUserId} onChange={(e) => setGrantUserId(e.target.value)} style={{ flex: 1, minWidth: 140 }}>
                  {friends.map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.display_name} (@{f.username})
                    </option>
                  ))}
                </select>
                <select value={grantPerm} onChange={(e) => setGrantPerm(e.target.value as 'trusted' | 'commenter' | 'viewer')}>
                  <option value="trusted">Trusted commenter (skips forwarding)</option>
                  <option value="commenter">Commenter</option>
                  <option value="viewer">Viewer</option>
                </select>
                <button type="button" className="btn sm" onClick={grantFriend} disabled={busy}>
                  <UserPlus size={12} /> Grant ({scopeType})
                </button>
              </div>
            </div>
          )}

          {/* Active Share Links for this review */}
          <div>
            <div className="eyebrow" style={{ marginBottom: 8 }}>Active Share Links Covering This Review ({shares.length})</div>
            {shares.length === 0 ? (
              <div className="muted" style={{ fontSize: 12 }}>No active share links yet.</div>
            ) : (
              <div className="queue" style={{ marginBottom: 0 }}>
                {shares.map((s) => (
                  <div className="queue-row" key={s.id} style={{ padding: '9px 12px' }}>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div className="row-title" style={{ fontSize: 12.5 }}>{s.label || `${s.scope_type}: ${s.scope_value}`}</div>
                      <div className="row-meta">
                        <span className={`pill ${s.permission === 'commenter' ? 'amber' : 'blue'}`}>{s.permission}</span>
                        <span className="pill">{s.scope_type}</span>
                        <span>{s.use_count} visit{s.use_count === 1 ? '' : 's'}</span>
                        <span>· {s.expires_at ? `expires ${s.expires_at.slice(0, 10)}` : 'no expiry'}</span>
                        <span>· {formatRelativeTime(s.created_at)}</span>
                      </div>
                    </div>
                    <div className="row-actions">
                      <button type="button" className="btn sm" onClick={() => copyShareUrl(s)}>
                        {copiedId === s.id ? <Check size={12} /> : <ClipboardCopy size={12} />}
                        {copiedId === s.id ? 'Copied' : 'Copy'}
                      </button>
                      <button
                        type="button"
                        className="btn ghost sm"
                        disabled={busy}
                        onClick={() => revokeShare(s.id)}
                        title="Revoke share link"
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {err && <div style={{ color: 'var(--red)', fontSize: 12 }}>{err}</div>}
        </div>
      </div>
    </div>
  )
}

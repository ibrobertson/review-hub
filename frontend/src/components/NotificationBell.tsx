import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowLeft, Bell, BellOff, Check, Settings } from 'lucide-react'
import { api, formatRelativeTime } from '../api'
import type { NotificationItem, NotificationPrefs } from '../types'
import { errorMessage } from '../utils'

interface Props {
  /** Bumped when the server says this person has a new notification. */
  refreshKey: number
  /** Go to what the notification is about. */
  onOpen: (n: NotificationItem) => void
}

export function NotificationBell({ refreshKey, onOpen }: Props) {
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState<NotificationItem[]>([])
  const [unread, setUnread] = useState(0)
  const [enabled, setEnabled] = useState(true)
  const [showSettings, setShowSettings] = useState(false)
  const [prefs, setPrefs] = useState<NotificationPrefs | null>(null)
  const [savingPrefs, setSavingPrefs] = useState(false)
  const [err, setErr] = useState('')
  const boxRef = useRef<HTMLDivElement>(null)
  const loadSeqRef = useRef(0)

  const load = useCallback(() => {
    const seq = ++loadSeqRef.current
    api
      .listNotifications()
      .then((r) => {
        if (seq !== loadSeqRef.current) return
        setItems(r.notifications)
        setUnread(r.unread)
        setEnabled(r.enabled)
      })
      .catch(() => {})
  }, [])

  useEffect(() => {
    load()
  }, [load, refreshKey])

  // Close when clicking outside or pressing Escape.
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const openSettings = async () => {
    setShowSettings(true)
    setErr('')
    try {
      setPrefs(await api.getNotificationPrefs())
    } catch (ex) {
      setErr(errorMessage(ex, 'Could not load settings.'))
    }
  }

  const savePrefs = async (change: { enabled?: boolean; kinds?: Record<string, boolean> }) => {
    if (savingPrefs) return
    setSavingPrefs(true)
    setErr('')
    try {
      const next = await api.saveNotificationPrefs(change)
      setPrefs(next)
      setEnabled(next.enabled)
    } catch (ex) {
      setErr(errorMessage(ex, 'Could not save.'))
    } finally {
      setSavingPrefs(false)
    }
  }

  const click = (n: NotificationItem) => {
    setOpen(false)
    onOpen(n)
    if (!n.read) {
      api
        .markNotificationsRead({ ids: [n.id] })
        .then((r) => {
          setUnread(r.unread)
          setItems((cur) => cur.map((x) => (x.id === n.id ? { ...x, read: true } : x)))
        })
        .catch(() => {})
    }
  }

  const markAll = async () => {
    try {
      const r = await api.markNotificationsRead({ all: true })
      setUnread(r.unread)
      setItems((cur) => cur.map((x) => ({ ...x, read: true })))
    } catch (ex) {
      setErr(errorMessage(ex, 'Could not mark notifications read.'))
    }
  }

  return (
    <div className="notif" ref={boxRef}>
      <button
        type="button"
        className="btn ghost notif-bell"
        onClick={() => {
          const next = !open
          setOpen(next)
          setShowSettings(false)
          if (next) load()
        }}
        title={enabled ? 'Notifications' : 'Notifications are off'}
        aria-label={unread ? `Notifications, ${unread} unread` : 'Notifications'}
        aria-expanded={open}
      >
        {enabled ? <Bell size={15} /> : <BellOff size={15} />}
        {unread > 0 && <span className="notif-count">{unread > 99 ? '99+' : unread}</span>}
      </button>

      {open && (
        <div className="notif-panel" role="dialog" aria-label="Notifications">
          {showSettings ? (
            <>
              <div className="notif-head">
                <button type="button" className="btn ghost sm" onClick={() => setShowSettings(false)} aria-label="Back">
                  <ArrowLeft size={13} />
                </button>
                <strong>Notification settings</strong>
              </div>
              <div className="notif-settings">
                {!prefs && !err && <div className="muted">Loading…</div>}
                {prefs && (
                  <>
                    <label className="notif-toggle master">
                      <input
                        type="checkbox"
                        checked={prefs.enabled}
                        disabled={savingPrefs}
                        onChange={(e) => savePrefs({ enabled: e.target.checked })}
                      />
                      <span>
                        <strong>Notifications on</strong>
                        <span className="muted">Turn off to stop all new notifications. Your choices below are kept.</span>
                      </span>
                    </label>
                    {prefs.kinds.map((k) => (
                      <label key={k.key} className={`notif-toggle ${prefs.enabled ? '' : 'disabled'}`}>
                        <input
                          type="checkbox"
                          checked={k.on}
                          disabled={!prefs.enabled || savingPrefs}
                          onChange={(e) => savePrefs({ kinds: { [k.key]: e.target.checked } })}
                        />
                        <span>
                          <strong>{k.label}</strong>
                          <span className="muted">{k.description}</span>
                        </span>
                      </label>
                    ))}
                  </>
                )}
                {err && (
                  <div role="alert" style={{ color: 'var(--red)', fontSize: 12 }}>
                    {err}
                  </div>
                )}
              </div>
            </>
          ) : (
            <>
              <div className="notif-head">
                <strong>Notifications</strong>
                <span style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
                  {unread > 0 && (
                    <button type="button" className="btn ghost sm" onClick={markAll} title="Mark all as read">
                      <Check size={12} /> Mark all read
                    </button>
                  )}
                  <button type="button" className="btn ghost sm" onClick={openSettings} title="Notification settings" aria-label="Notification settings">
                    <Settings size={13} />
                  </button>
                </span>
              </div>
              {err && (
                <div role="alert" style={{ color: 'var(--red)', fontSize: 12, padding: '6px 12px' }}>
                  {err}
                </div>
              )}
              {!enabled && (
                <div className="notif-off">
                  Notifications are off.{' '}
                  <button type="button" className="link-btn" onClick={openSettings}>
                    Change in settings
                  </button>
                </div>
              )}
              <div className="notif-list">
                {items.length === 0 ? (
                  <div className="muted notif-empty">Nothing yet. Replies, mentions and new reviews show up here.</div>
                ) : (
                  items.map((n) => (
                    <button type="button" key={n.id} className={`notif-item ${n.read ? '' : 'unread'}`} onClick={() => click(n)}>
                      <span className="notif-title">{n.title}</span>
                      {n.body && <span className="notif-body">{n.body}</span>}
                      <span className="notif-meta">
                        {n.project_slug && <span className="mono">{n.project_slug}</span>}
                        <span>{formatRelativeTime(n.created_at)}</span>
                      </span>
                    </button>
                  ))
                )}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  )
}

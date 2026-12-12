import { useCallback, useEffect, useState } from 'react'
import { Laptop, LogOut, MonitorSmartphone, Smartphone, Tablet, X } from 'lucide-react'
import { api, formatRelativeTime, type DeviceSession } from '../api'

interface Props {
  open: boolean
  onClose: () => void
  /** Called when this browser's own session was signed out from the list. */
  onSignedOutHere: () => void
}

/** A readable "Chrome on Windows" style name from a browser's user agent. */
export function describeDevice(ua: string): { name: string; kind: 'phone' | 'tablet' | 'computer' } {
  if (!ua) return { name: 'Unknown browser', kind: 'computer' }
  const browser = /Edg\//.test(ua)
    ? 'Edge'
    : /OPR\/|Opera/.test(ua)
      ? 'Opera'
      : /Firefox\/|FxiOS/.test(ua)
        ? 'Firefox'
        : /Chrome\/|CriOS/.test(ua)
          ? 'Chrome'
          : /Safari\//.test(ua)
            ? 'Safari'
            : /curl|python|httpx|node/i.test(ua)
              ? 'Script'
              : 'Browser'
  const os = /iPhone/.test(ua)
    ? 'iPhone'
    : /iPad/.test(ua)
      ? 'iPad'
      : /Android/.test(ua)
        ? 'Android'
        : /Windows/.test(ua)
          ? 'Windows'
          : /Mac OS X|Macintosh/.test(ua)
            ? 'Mac'
            : /CrOS/.test(ua)
              ? 'ChromeOS'
              : /Linux/.test(ua)
                ? 'Linux'
                : ''
  const kind = /iPad|Tablet/.test(ua) || (/Android/.test(ua) && !/Mobile/.test(ua))
    ? 'tablet'
    : /iPhone|Mobile/.test(ua)
      ? 'phone'
      : 'computer'
  return { name: os ? `${browser} on ${os}` : browser, kind }
}

/** Says where a sign-in came from, in words, for addresses that aren't on the internet. */
export function describeAddress(ip: string): string {
  if (!ip || ip === 'unknown') return 'Unknown address'
  const m = ip.match(/^(\d+)\.(\d+)\.\d+\.\d+$/)
  if (m) {
    const a = Number(m[1])
    const b = Number(m[2])
    if (a === 100 && b >= 64 && b <= 127) return `Tailscale · ${ip}`
    if (a === 10 || a === 127 || (a === 192 && b === 168) || (a === 172 && b >= 16 && b <= 31))
      return `Local network · ${ip}`
  }
  return ip
}

export function DevicesModal({ open, onClose, onSignedOutHere }: Props) {
  const [sessions, setSessions] = useState<DeviceSession[] | null>(null)
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [note, setNote] = useState('')

  const load = useCallback(() => {
    setErr('')
    api
      .listSessions()
      .then((r) => setSessions(r.sessions))
      .catch((ex) => setErr(ex instanceof Error ? ex.message.replace(/^\d{3}: /, '') : 'Could not load devices.'))
  }, [])

  useEffect(() => {
    if (open) {
      setNote('')
      load()
    }
  }, [open, load])

  if (!open) return null

  const close = () => {
    setSessions(null)
    setErr('')
    setNote('')
    onClose()
  }

  const signOut = async (s: DeviceSession) => {
    setBusy(s.id)
    setErr('')
    try {
      const r = await api.revokeSession(s.id)
      if (r.signed_out_current) {
        onSignedOutHere()
        return
      }
      setNote(`Signed out ${describeDevice(s.user_agent).name}.`)
      load()
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message.replace(/^\d{3}: /, '') : 'Could not sign that device out.')
      load()
    } finally {
      setBusy('')
    }
  }

  const signOutOthers = async () => {
    setBusy('others')
    setErr('')
    try {
      const r = await api.revokeOtherSessions()
      setNote(r.signed_out === 1 ? 'Signed out 1 other device.' : `Signed out ${r.signed_out} other devices.`)
      load()
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message.replace(/^\d{3}: /, '') : 'Could not sign the other devices out.')
    } finally {
      setBusy('')
    }
  }

  const others = sessions?.filter((s) => !s.current).length ?? 0

  return (
    <div className="modal-backdrop" onClick={close} role="dialog" aria-modal="true" aria-label="Signed-in devices">
      <div className="modal" style={{ width: 'min(520px, 100%)' }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <MonitorSmartphone size={15} color="var(--orange)" /> Signed-in devices
          </span>
          <button type="button" className="btn ghost sm" onClick={close} aria-label="Close">
            <X size={15} />
          </button>
        </div>

        <div className="modal-body" style={{ display: 'grid', gap: 12 }}>
          <p className="muted" style={{ margin: 0, fontSize: 12, lineHeight: 1.5 }}>
            Browsers signed in to your account. If you don’t recognise one, sign it out and change your password.
            Agent keys aren’t listed here.
          </p>

          {!sessions && !err && <div className="muted" style={{ fontSize: 12 }}>Loading…</div>}

          {sessions && (
            <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 8 }}>
              {sessions.map((s) => {
                const d = describeDevice(s.user_agent)
                const Icon = d.kind === 'phone' ? Smartphone : d.kind === 'tablet' ? Tablet : Laptop
                return (
                  <li
                    key={s.id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 10,
                      padding: '9px 10px',
                      border: '1px solid var(--line)',
                      borderRadius: 8,
                    }}
                  >
                    <Icon size={18} className="muted" style={{ flexShrink: 0 }} />
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div style={{ fontSize: 12.5, fontWeight: 600, display: 'flex', gap: 6, alignItems: 'center' }}>
                        {d.name}
                        {s.current && (
                          <span className="pill green" style={{ fontSize: 10 }}>
                            This browser
                          </span>
                        )}
                      </div>
                      <div
                        className="muted"
                        style={{ fontSize: 11, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                        title={s.user_agent}
                      >
                        {describeAddress(s.ip)} · active {s.current ? 'now' : formatRelativeTime(s.last_seen_at)} ·
                        signed in {formatRelativeTime(s.created_at)}
                      </div>
                    </div>
                    <button
                      type="button"
                      className="btn ghost sm"
                      onClick={() => signOut(s)}
                      disabled={Boolean(busy)}
                      title={s.current ? 'Sign out this browser' : 'Sign out this device'}
                    >
                      <LogOut size={13} /> {busy === s.id ? 'Signing out…' : 'Sign out'}
                    </button>
                  </li>
                )
              })}
            </ul>
          )}

          {note && <div style={{ fontSize: 12, color: 'var(--green)' }}>{note}</div>}
          {err && (
            <div role="alert" style={{ color: 'var(--red)', fontSize: 12 }}>
              {err}
            </div>
          )}

          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
            <button
              type="button"
              className="btn ghost"
              onClick={signOutOthers}
              disabled={Boolean(busy) || others === 0}
            >
              {busy === 'others' ? 'Signing out…' : 'Sign out all other devices'}
            </button>
            <button type="button" className="btn primary" onClick={close}>
              Done
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}

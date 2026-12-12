import { useState } from 'react'
import { Check, KeyRound, X } from 'lucide-react'
import { api } from '../api'

interface Props {
  open: boolean
  username: string
  onClose: () => void
  /** Set when the account must choose a new password (too short, common, or set by the admin). */
  required?: boolean
}

const MIN_LENGTH = 15

export function PasswordModal({ open, username, onClose, required = false }: Props) {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [done, setDone] = useState(false)

  if (!open) return null

  const close = () => {
    setCurrent('')
    setNext('')
    setConfirm('')
    setErr('')
    setDone(false)
    onClose()
  }

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErr('')
    if (next.length < MIN_LENGTH) {
      setErr(`New password must be at least ${MIN_LENGTH} characters.`)
      return
    }
    if (next !== confirm) {
      setErr('The new passwords don’t match.')
      return
    }
    if (next === current) {
      setErr('The new password is the same as the current one.')
      return
    }
    setBusy(true)
    try {
      await api.changePassword({ current_password: current, new_password: next })
      setDone(true)
      setCurrent('')
      setNext('')
      setConfirm('')
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message.replace(/^\d{3}: /, '') : 'Could not change the password.')
    } finally {
      setBusy(false)
    }
  }

  const field = { display: 'grid', gap: 4, fontSize: 12 } as const
  const input = { padding: '7px 9px' } as const

  return (
    <div className="modal-backdrop" onClick={close} role="dialog" aria-modal="true" aria-label="Change password">
      <div className="modal" style={{ width: 'min(420px, 100%)' }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <KeyRound size={15} color="var(--orange)" /> Change password
          </span>
          <button type="button" className="btn ghost sm" onClick={close} aria-label="Close">
            <X size={15} />
          </button>
        </div>

        <div className="modal-body">
          {required && !done && (
            <p style={{ margin: '0 0 12px', fontSize: 12.5, lineHeight: 1.5 }}>
              Please choose a new password. Yours was set by the site admin, or doesn’t meet the new rules: at least{' '}
              {MIN_LENGTH} characters and not a common or leaked password. A few random words work well, and your
              browser’s password manager can suggest one.
            </p>
          )}
          {done ? (
            <div style={{ display: 'grid', gap: 12 }}>
              <p style={{ display: 'flex', alignItems: 'center', gap: 8, margin: 0 }}>
                <Check size={15} color="var(--green)" /> Password changed.
              </p>
              <p className="muted" style={{ fontSize: 12, margin: 0 }}>
                You stay signed in here. Any other browsers signed in to this account have been signed out.
              </p>
              <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                <button type="button" className="btn primary" onClick={close}>
                  Done
                </button>
              </div>
            </div>
          ) : (
            <form onSubmit={submit} style={{ display: 'grid', gap: 12 }}>
              {/* Hidden username helps password managers save the new password against the right account. */}
              <input type="text" name="username" autoComplete="username" value={username} hidden readOnly />
              <label style={field}>
                Current password
                <input
                  required
                  autoFocus
                  type="password"
                  autoComplete="current-password"
                  value={current}
                  onChange={(e) => setCurrent(e.target.value)}
                  style={input}
                />
              </label>
              <label style={field}>
                New password
                <input
                  required
                  type="password"
                  autoComplete="new-password"
                  minLength={MIN_LENGTH}
                  value={next}
                  onChange={(e) => setNext(e.target.value)}
                  placeholder={`At least ${MIN_LENGTH} characters, e.g. a few random words`}
                  style={input}
                />
              </label>
              <label style={field}>
                Confirm new password
                <input
                  required
                  type="password"
                  autoComplete="new-password"
                  value={confirm}
                  onChange={(e) => setConfirm(e.target.value)}
                  style={input}
                />
              </label>
              {err && (
                <div role="alert" style={{ color: 'var(--red)', fontSize: 12 }}>
                  {err}
                </div>
              )}
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                <button type="button" className="btn ghost" onClick={close} disabled={busy}>
                  {required ? 'Later' : 'Cancel'}
                </button>
                <button type="submit" className="btn primary" disabled={busy}>
                  {busy ? 'Saving…' : 'Change password'}
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  )
}

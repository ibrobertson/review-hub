import { useEffect, useState } from 'react'
import { Check, ClipboardCopy, KeyRound, Lock, ShieldCheck, UserPlus } from 'lucide-react'
import type { AuthState } from '../types'
import { api } from '../api'
import { copyTextToClipboard, errorMessage, MAX_PASSWORD_LEN, MIN_PASSWORD_LEN } from '../utils'

interface AuthScreenProps {
  needsSetup: boolean
  shareError?: string
  onAuthenticated: (actor: AuthState) => void
}

export function AuthScreen({ needsSetup, shareError, onAuthenticated }: AuthScreenProps) {
  const [username, setUsername] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPw, setConfirmPw] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(shareError || '')
  const [createdResult, setCreatedResult] = useState<{ actor: AuthState; apiKey: string } | null>(null)
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    if (shareError) setErr(shareError)
  }, [shareError])

  const handleSetup = async (e: React.FormEvent) => {
    e.preventDefault()
    if (busy) return
    if (password.length < MIN_PASSWORD_LEN) {
      setErr(`Password must be at least ${MIN_PASSWORD_LEN} characters. A few random words work well.`)
      return
    }
    if (password !== confirmPw) {
      setErr('Passwords do not match.')
      return
    }
    setBusy(true)
    setErr('')
    try {
      const res = await api.setupOwner({
        username: username.trim().toLowerCase(),
        display_name: displayName.trim() || username.trim(),
        password,
      })
      setCreatedResult({ actor: res.actor, apiKey: res.api_key })
    } catch (ex) {
      setErr(errorMessage(ex, 'Setup failed.'))
    } finally {
      setBusy(false)
    }
  }

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    setErr('')
    try {
      const res = await api.login({ username: username.trim().toLowerCase(), password })
      onAuthenticated(res.actor)
    } catch (ex) {
      setErr(errorMessage(ex, 'Sign in failed.'))
    } finally {
      setBusy(false)
    }
  }

  if (createdResult) {
    const envSnippet = `REVIEW_HUB_API_KEY=${createdResult.apiKey}`
    return (
      <div className="auth-shell">
        <div className="auth-card" style={{ maxWidth: 520 }}>
          <div className="auth-brand">
            <span className="brand-mark">R</span>
            <div>
              <strong>Owner Account Created</strong>
              <div className="muted" style={{ fontSize: 12 }}>Save your Agent API Key below</div>
            </div>
          </div>

          <div className="history-card" style={{ borderColor: '#2f5543', background: '#17231d', marginTop: 0 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 7, marginBottom: 8 }}>
              <KeyRound size={15} color="var(--green)" />
              <strong>Initial Agent API Key (shown once)</strong>
            </div>
            <p className="muted" style={{ fontSize: 12, marginBottom: 10 }}>
              Add this line to <code>~/.config/claude-gamedev-kit/hosts.env</code> so <code>send_review.py</code> and your AI agents can authenticate:
            </p>
            <div className="code-block" style={{ padding: 10, background: '#111315', borderRadius: 6, border: '1px solid var(--line)', userSelect: 'all' }}>
              {envSnippet}
            </div>
            <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
              <button
                type="button"
                className="btn sm"
                onClick={async () => {
                  const ok = await copyTextToClipboard(envSnippet)
                  if (ok) setCopied(true)
                }}
              >
                {copied ? <Check size={12} /> : <ClipboardCopy size={12} />}
                {copied ? 'Copied!' : 'Copy hosts.env line'}
              </button>
              <span className="muted" style={{ fontSize: 11, alignSelf: 'center' }}>
                You can generate or revoke keys anytime in Access &amp; Sharing.
              </span>
            </div>
          </div>

          <button className="btn primary" style={{ width: '100%', height: 38 }} onClick={() => onAuthenticated(createdResult.actor)}>
            Continue to Review Hub →
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="auth-shell">
      <form className="auth-card" onSubmit={needsSetup ? handleSetup : handleLogin}>
        <div className="auth-brand">
          <span className="brand-mark">R</span>
          <div>
            <strong>{needsSetup ? 'Set Up Review Hub' : 'Review Hub'}</strong>
            <div className="muted" style={{ fontSize: 12 }}>
              {needsSetup
                ? 'Create your Owner account to enable login, sharing, and permissions.'
                : 'Sign in with your account or open a shared review link.'}
            </div>
          </div>
        </div>

        <label>
          Username
          <input
            required
            autoFocus
            autoComplete="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder={needsSetup ? 'e.g. admin' : 'username'}
          />
        </label>

        {needsSetup && (
          <label>
            Display Name
            <input
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="e.g. Alex"
            />
          </label>
        )}

        <label>
          Password
          <input
            required
            type="password"
            maxLength={MAX_PASSWORD_LEN}
            autoComplete={needsSetup ? 'new-password' : 'current-password'}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder={needsSetup ? `At least ${MIN_PASSWORD_LEN} characters` : 'Password'}
          />
        </label>

        {needsSetup && (
          <label>
            Confirm Password
            <input
              required
              type="password"
              autoComplete="new-password"
              value={confirmPw}
              onChange={(e) => setConfirmPw(e.target.value)}
              placeholder="Repeat password"
            />
          </label>
        )}

        {err && (
          <div style={{ padding: '8px 10px', borderRadius: 6, background: '#4a2626', color: '#f6a09a', fontSize: 12 }}>
            {err}
          </div>
        )}

        <button type="submit" className="btn primary" style={{ width: '100%', height: 38 }} disabled={busy}>
          {needsSetup ? <ShieldCheck size={15} /> : <Lock size={14} />}
          {busy ? 'Please wait…' : needsSetup ? 'Create Owner Account & Generate Agent Key' : 'Sign In'}
        </button>

        {needsSetup && (
          <p className="muted" style={{ fontSize: 11.5, textAlign: 'center' }}>
            <UserPlus size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
            After setup, you can create Friend accounts and scoped Share Links from any review.
          </p>
        )}
      </form>
    </div>
  )
}

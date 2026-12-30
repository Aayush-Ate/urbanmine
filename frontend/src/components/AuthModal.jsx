import { useEffect, useState } from 'react'
import signinArt from '../assets/illustrations/signin.svg'

const MODE_TITLE = {
  login: 'Sign In',
  register: 'Create Account',
  forgot: 'Forgot password',
  reset: 'Reset password',
}

export default function AuthModal({ apiBase, reason, onSuccess, onClose }) {
  const [mode, setMode] = useState('login')
  const [form, setForm] = useState({ name: '', email: '', password: '', token: '' })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [info, setInfo] = useState('')
  const [showPw, setShowPw] = useState(false)

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const switchMode = (next) => {
    setMode(next)
    setError('')
    setInfo('')
    setShowPw(false)
  }

  const detailText = (j, fallback) => {
    const detail = j?.detail
    if (Array.isArray(detail)) return detail.map(d => d.msg).filter(Boolean).join(' ') || fallback
    return detail || fallback
  }

  const submit = async (e) => {
    e.preventDefault()
    if (busy) return
    setError('')
    setInfo('')
    setBusy(true)
    try {
      if (mode === 'forgot') {
        const r = await fetch(`${apiBase}/api/auth/forgot-password`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email: form.email }),
        })
        const j = await r.json().catch(() => ({}))
        if (!r.ok) { setError(detailText(j, 'Could not send the reset email. Try again.')); return }
        setInfo('If that email has an account, a reset token is on its way. Check your inbox, then paste the token below.')
        setMode('reset')
        return
      }
      if (mode === 'reset') {
        const r = await fetch(`${apiBase}/api/auth/reset-password`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ token: form.token.trim(), new_password: form.password }),
        })
        const j = await r.json().catch(() => ({}))
        if (!r.ok) { setError(detailText(j, 'That token or password was not accepted.')); return }
        setForm(f => ({ ...f, password: '', token: '' }))
        setMode('login')
        setInfo('Password reset. Sign in with your new password.')
        return
      }

      const endpoint = mode === 'login' ? '/api/auth/login' : '/api/auth/register'
      const body = mode === 'login'
        ? { email: form.email, password: form.password }
        : { name: form.name, email: form.email, password: form.password }

      const r = await fetch(`${apiBase}${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) {
        setError(detailText(j, 'Authentication failed. Check your details and try again.'))
        return
      }
      onSuccess(j)
    } catch {
      setError('Could not reach the server. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="crop-modal" role="dialog" aria-modal="true" aria-label="Account" onClick={onClose}>
      <div className="auth-modal card bezel" onClick={e => e.stopPropagation()}>
        <div className="card-in">
          <img className="auth-ill" src={signinArt} alt="" aria-hidden="true" />
          <div className="auth-head">
            <h2>{MODE_TITLE[mode]}</h2>
            <div className="unit-toggle" role="tablist" aria-label="Authentication mode">
              <button
                type="button" role="tab" aria-selected={mode === 'login'}
                className={mode === 'login' ? 'on' : ''}
                onClick={() => switchMode('login')}
              >Sign In</button>
              <button
                type="button" role="tab" aria-selected={mode === 'register'}
                className={mode === 'register' ? 'on' : ''}
                onClick={() => switchMode('register')}
              >Sign Up</button>
            </div>
          </div>

          {reason && <p className="muted small auth-reason">{reason}</p>}
          {info && <p className="ok-box auth-info" role="status">{info}</p>}

          <form className="auth-form" onSubmit={submit}>
            {mode === 'register' && (
              <label>Name
                <input
                  required autoFocus autoComplete="name"
                  placeholder="Your name or company"
                  value={form.name}
                  onChange={e => setForm({ ...form, name: e.target.value })}
                />
              </label>
            )}

            {(mode === 'login' || mode === 'register' || mode === 'forgot') && (
              <label>Email
                <input
                  required type="email" autoFocus={mode !== 'register'} autoComplete="email"
                  placeholder="you@example.com"
                  value={form.email}
                  onChange={e => setForm({ ...form, email: e.target.value })}
                />
              </label>
            )}

            {mode === 'reset' && (
              <label>Reset token
                <input
                  required autoComplete="off" spellCheck="false"
                  placeholder="Paste the token from the email"
                  value={form.token}
                  onChange={e => setForm({ ...form, token: e.target.value })}
                />
              </label>
            )}

            {(mode === 'login' || mode === 'register' || mode === 'reset') && (
              <label>{mode === 'reset' ? 'New password' : 'Password'}
                <span className="pw-wrap">
                  <input
                    required type={showPw ? 'text' : 'password'} minLength={mode === 'login' ? 1 : 8}
                    autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                    placeholder={mode === 'login' ? 'Your password' : 'At least 8 characters'}
                    value={form.password}
                    onChange={e => setForm({ ...form, password: e.target.value })}
                  />
                  <button type="button" className="pw-toggle" onClick={() => setShowPw(v => !v)}
                    aria-label={showPw ? 'Hide password' : 'Show password'} aria-pressed={showPw}>
                    {showPw ? 'Hide' : 'Show'}
                  </button>
                </span>
              </label>
            )}

            {mode === 'login' && (
              <button type="button" className="auth-link" onClick={() => switchMode('forgot')}>
                Forgot password?
              </button>
            )}

            {error && <div className="err" role="alert">{error}</div>}

            <div className="auth-actions">
              <button type="submit" className="cta sm" disabled={busy}>
                {busy ? 'Please wait…' : (
                  mode === 'forgot' ? 'Send reset token'
                    : mode === 'reset' ? 'Reset password'
                      : (mode === 'login' ? 'Sign In' : 'Sign Up')
                )}
                <span className="cta-ic">→</span>
              </button>
              {mode === 'forgot' || mode === 'reset' ? (
                <button type="button" className="cta ghost sm" onClick={() => switchMode('login')}>
                  Back to sign in
                </button>
              ) : (
                <button type="button" className="cta ghost sm" onClick={onClose}>Cancel</button>
              )}
            </div>
          </form>
        </div>
      </div>
    </div>
  )
}

import { useEffect, useState } from 'react'
import signinArt from '../assets/illustrations/signin.svg'

export default function AuthModal({ apiBase, reason, onSuccess, onClose }) {
  const [mode, setMode] = useState('login')
  const [form, setForm] = useState({ name: '', email: '', password: '' })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [showPw, setShowPw] = useState(false)

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const submit = async (e) => {
    e.preventDefault()
    if (busy) return
    setError('')
    setBusy(true)
    try {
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
        const msg = Array.isArray(j.detail)
          ? j.detail.map(d => d.msg).join(' ')
          : (j.detail || 'Authentication failed. Check your details and try again.')
        setError(msg)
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
    <div className="crop-modal" role="dialog" aria-modal="true" aria-label="Account sign in" onClick={onClose}>
      <div className="auth-modal card bezel" onClick={e => e.stopPropagation()}>
        <div className="card-in">
          <img className="auth-ill" src={signinArt} alt="" aria-hidden="true" />
          <div className="auth-head">
            <h2>{mode === 'login' ? 'Sign In' : 'Create Account'}</h2>
            <div className="unit-toggle" role="tablist" aria-label="Authentication mode">
              <button
                type="button" role="tab" aria-selected={mode === 'login'}
                className={mode === 'login' ? 'on' : ''}
                onClick={() => { setMode('login'); setError('') }}
              >Sign In</button>
              <button
                type="button" role="tab" aria-selected={mode === 'register'}
                className={mode === 'register' ? 'on' : ''}
                onClick={() => { setMode('register'); setError('') }}
              >Sign Up</button>
            </div>
          </div>

          {reason && <p className="muted small auth-reason">{reason}</p>}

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
            <label>Email
              <input
                required type="email" autoFocus={mode === 'login'} autoComplete="email"
                placeholder="you@example.com"
                value={form.email}
                onChange={e => setForm({ ...form, email: e.target.value })}
              />
            </label>
            <label>Password
              <span className="pw-wrap">
                <input
                  required type={showPw ? 'text' : 'password'} minLength={mode === 'register' ? 6 : 1}
                  autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                  placeholder={mode === 'register' ? 'At least 6 characters' : 'Your password'}
                  value={form.password}
                  onChange={e => setForm({ ...form, password: e.target.value })}
                />
                <button type="button" className="pw-toggle" onClick={() => setShowPw(v => !v)}
                  aria-label={showPw ? 'Hide password' : 'Show password'} aria-pressed={showPw}>
                  {showPw ? 'Hide' : 'Show'}
                </button>
              </span>
            </label>

            {error && <div className="err" role="alert">{error}</div>}

            <div className="auth-actions">
              <button type="submit" className="cta sm" disabled={busy}>
                {busy ? 'Please wait…' : (mode === 'login' ? 'Sign In' : 'Sign Up')}
                <span className="cta-ic">→</span>
              </button>
              <button type="button" className="cta ghost sm" onClick={onClose}>Cancel</button>
            </div>
          </form>
        </div>
      </div>
    </div>
  )
}

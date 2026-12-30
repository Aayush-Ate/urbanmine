import { useEffect, useState } from 'react'

function detailText(j, fallback) {
  const detail = j?.detail
  if (Array.isArray(detail)) return detail.map(d => d.msg).filter(Boolean).join(' ') || fallback
  return detail || fallback
}

export default function ProfileModal({ apiBase, token, user, onSession, onUserChange, onLogout, onClose }) {
  const [profile, setProfile] = useState({
    name: user?.name || '', phone: user?.phone || '', company: user?.company || '',
  })
  const [profileMsg, setProfileMsg] = useState('')
  const [profileErr, setProfileErr] = useState('')
  const [pw, setPw] = useState({ current: '', next: '' })
  const [pwMsg, setPwMsg] = useState('')
  const [pwErr, setPwErr] = useState('')
  const [verifyToken, setVerifyToken] = useState('')
  const [verifyMsg, setVerifyMsg] = useState('')
  const [verifyErr, setVerifyErr] = useState('')
  const [deletePw, setDeletePw] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [deleteErr, setDeleteErr] = useState('')
  const [busy, setBusy] = useState('')

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const authHeaders = { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` }

  const run = async (key, fn) => {
    if (busy) return
    setBusy(key)
    try {
      await fn()
    } catch {
      // each handler sets its own inline error; keep the promise handled
    } finally {
      setBusy('')
    }
  }

  const saveProfile = () => run('profile', async () => {
    setProfileErr(''); setProfileMsg('')
    try {
      const r = await fetch(`${apiBase}/api/auth/me`, {
        method: 'PATCH', headers: authHeaders,
        body: JSON.stringify({
          name: profile.name, phone: profile.phone, company: profile.company,
        }),
      })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) { setProfileErr(detailText(j, 'Could not save your profile.')); return }
      onUserChange?.(j.user)
      setProfileMsg('Profile saved.')
    } catch {
      setProfileErr('Could not reach the server. Profile was not saved.')
    }
  })

  const changePassword = () => run('password', async () => {
    setPwErr(''); setPwMsg('')
    try {
      const r = await fetch(`${apiBase}/api/auth/change-password`, {
        method: 'POST', headers: authHeaders,
        body: JSON.stringify({ current_password: pw.current, new_password: pw.next }),
      })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) { setPwErr(detailText(j, 'Could not change the password.')); return }
      setPw({ current: '', next: '' })
      onSession?.(j.token, j.user)
      setPwMsg('Password changed. Other sessions were signed out.')
    } catch {
      setPwErr('Could not reach the server. Password was not changed.')
    }
  })

  const resendVerification = () => run('resend', async () => {
    setVerifyErr(''); setVerifyMsg('')
    try {
      const r = await fetch(`${apiBase}/api/auth/verify-email/resend`, {
        method: 'POST', headers: { Authorization: `Bearer ${token}` },
      })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) { setVerifyErr(detailText(j, 'Could not send a verification email.')); return }
      setVerifyMsg('If this address is not verified, a token is on its way to your inbox.')
    } catch {
      setVerifyErr('Could not reach the server.')
    }
  })

  const verifyEmail = () => run('verify', async () => {
    setVerifyErr(''); setVerifyMsg('')
    try {
      const r = await fetch(`${apiBase}/api/auth/verify-email`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token: verifyToken.trim() }),
      })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) { setVerifyErr(detailText(j, 'That verification token was not accepted.')); return }
      onUserChange?.(j.user)
      setVerifyToken('')
      setVerifyMsg('Email verified.')
    } catch {
      setVerifyErr('Could not reach the server.')
    }
  })

  const logoutAll = () => run('logout-all', async () => {
    try {
      await fetch(`${apiBase}/api/auth/logout-all`, {
        method: 'POST', headers: { Authorization: `Bearer ${token}` },
      })
    } catch {
      // session is cleared locally either way
    }
    onLogout?.()
  })

  const deleteAccount = () => run('delete', async () => {
    setDeleteErr('')
    try {
      const r = await fetch(`${apiBase}/api/auth/me`, {
        method: 'DELETE', headers: authHeaders,
        body: JSON.stringify({ password: deletePw }),
      })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) {
        setDeleteErr(detailText(j, 'Could not delete the account.'))
        setConfirmDelete(false)
        return
      }
      onLogout?.()
    } catch {
      setDeleteErr('Could not reach the server. Account was not deleted.')
    }
  })

  return (
    <div className="crop-modal" role="dialog" aria-modal="true" aria-label="Account profile" onClick={onClose}>
      <div className="auth-modal profile-modal card bezel" onClick={e => e.stopPropagation()}>
        <div className="card-in">
          <div className="auth-head">
            <h2>Account</h2>
            <button type="button" className="crop-toggle" onClick={onClose}>Close</button>
          </div>
          <p className="muted small auth-reason">{user?.email}</p>

          <section className="profile-section">
            <h3>Profile</h3>
            <div className="profile-form">
              <label>Name
                <input value={profile.name} autoComplete="name"
                  onChange={e => setProfile({ ...profile, name: e.target.value })} />
              </label>
              <div className="frow">
                <label>Phone
                  <input value={profile.phone} placeholder="+91 98765 43210" autoComplete="tel"
                    onChange={e => setProfile({ ...profile, phone: e.target.value })} />
                </label>
                <label>Company
                  <input value={profile.company} placeholder="Your company" autoComplete="organization"
                    onChange={e => setProfile({ ...profile, company: e.target.value })} />
                </label>
              </div>
              {profileErr && <div className="err" role="alert">{profileErr}</div>}
              {profileMsg && <div className="ok-box" role="status">{profileMsg}</div>}
              <div className="auth-actions">
                <button type="button" className="cta sm" onClick={saveProfile} disabled={busy === 'profile'}>
                  {busy === 'profile' ? 'Saving…' : 'Save profile'}
                </button>
              </div>
            </div>
          </section>

          <section className="profile-section">
            <h3>Email verification</h3>
            {user?.email_verified ? (
              <p className="muted small">This email is verified.</p>
            ) : (
              <div className="profile-form">
                <p className="muted small">Verify your email so buyers and sellers know the address is real.</p>
                {verifyErr && <div className="err" role="alert">{verifyErr}</div>}
                {verifyMsg && <div className="ok-box" role="status">{verifyMsg}</div>}
                <div className="auth-actions">
                  <button type="button" className="cta ghost sm" onClick={resendVerification} disabled={busy === 'resend'}>
                    {busy === 'resend' ? 'Sending…' : 'Send verification email'}
                  </button>
                </div>
                <label>Verification token
                  <input value={verifyToken} placeholder="Paste the token from the email"
                    autoComplete="off" spellCheck="false"
                    onChange={e => setVerifyToken(e.target.value)} />
                </label>
                <div className="auth-actions">
                  <button type="button" className="cta sm" onClick={verifyEmail}
                    disabled={busy === 'verify' || !verifyToken.trim()}>
                    {busy === 'verify' ? 'Verifying…' : 'Verify email'}
                  </button>
                </div>
              </div>
            )}
          </section>

          <section className="profile-section">
            <h3>Password</h3>
            <div className="profile-form">
              <div className="frow">
                <label>Current password
                  <input type="password" autoComplete="current-password" value={pw.current}
                    onChange={e => setPw({ ...pw, current: e.target.value })} />
                </label>
                <label>New password
                  <input type="password" autoComplete="new-password" minLength={8} value={pw.next}
                    placeholder="At least 8 characters"
                    onChange={e => setPw({ ...pw, next: e.target.value })} />
                </label>
              </div>
              {pwErr && <div className="err" role="alert">{pwErr}</div>}
              {pwMsg && <div className="ok-box" role="status">{pwMsg}</div>}
              <div className="auth-actions">
                <button type="button" className="cta sm" onClick={changePassword}
                  disabled={busy === 'password' || !pw.current || pw.next.length < 8}>
                  {busy === 'password' ? 'Updating…' : 'Change password'}
                </button>
                <button type="button" className="cta ghost sm" onClick={logoutAll} disabled={busy === 'logout-all'}>
                  Log out all devices
                </button>
              </div>
            </div>
          </section>

          <section className="profile-section profile-danger">
            <h3>Delete account</h3>
            <div className="profile-form">
              <p className="muted small">Removes your listings and requests. Confirm with your password.</p>
              {deleteErr && <div className="err" role="alert">{deleteErr}</div>}
              {confirmDelete ? (
                <>
                  <label>Password
                    <input type="password" autoComplete="current-password" value={deletePw}
                      onChange={e => setDeletePw(e.target.value)} />
                  </label>
                  <div className="auth-actions">
                    <button type="button" className="cta sm danger" onClick={deleteAccount}
                      disabled={busy === 'delete' || !deletePw}>
                      {busy === 'delete' ? 'Deleting…' : 'Confirm delete'}
                    </button>
                    <button type="button" className="cta ghost sm" onClick={() => setConfirmDelete(false)} disabled={busy === 'delete'}>
                      Keep account
                    </button>
                  </div>
                </>
              ) : (
                <div className="auth-actions">
                  <button type="button" className="cta ghost sm" onClick={() => setConfirmDelete(true)}>
                    Delete my account
                  </button>
                </div>
              )}
            </div>
          </section>
        </div>
      </div>
    </div>
  )
}

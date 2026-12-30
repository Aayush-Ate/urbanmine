import { useEffect, useState } from 'react'

function detailText(j, fallback) {
  const detail = j?.detail
  if (Array.isArray(detail)) return detail.map(d => d.msg).filter(Boolean).join(' ') || fallback
  return detail || fallback
}

export default function ReportModal({ apiBase, token, listing, onClose, onReported }) {
  const [reason, setReason] = useState('misleading')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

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
      const r = await fetch(`${apiBase}/api/listings/${listing.id}/reports`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ reason, message }),
      })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) { setError(detailText(j, 'Could not send that report.')); return }
      onReported?.()
    } catch {
      setError('Could not reach the server. Report was not sent.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="crop-modal" role="dialog" aria-modal="true" aria-label="Report listing" onClick={onClose}>
      <div className="auth-modal card bezel" onClick={e => e.stopPropagation()}>
        <div className="card-in">
          <div className="auth-head">
            <h2>Report listing</h2>
            <button type="button" className="crop-toggle" onClick={onClose}>Close</button>
          </div>
          <p className="muted small auth-reason">{listing.title}</p>
          <form className="auth-form" onSubmit={submit}>
            <label>Reason
              <select value={reason} onChange={e => setReason(e.target.value)}>
                <option value="misleading">Misleading listing</option>
                <option value="spam">Spam or duplicate</option>
                <option value="unsafe">Unsafe or hazardous</option>
                <option value="unavailable">No longer available</option>
                <option value="other">Something else</option>
              </select>
            </label>
            <label>Details (optional)
              <input value={message} maxLength={500} placeholder="What looks wrong?"
                onChange={e => setMessage(e.target.value)} />
            </label>
            {error && <div className="err" role="alert">{error}</div>}
            <div className="auth-actions">
              <button type="submit" className="cta sm" disabled={busy}>
                {busy ? 'Sending…' : 'Send report'}<span className="cta-ic">→</span>
              </button>
              <button type="button" className="cta ghost sm" onClick={onClose}>Cancel</button>
            </div>
          </form>
        </div>
      </div>
    </div>
  )
}

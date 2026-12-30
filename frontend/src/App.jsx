// UrbanMine Frontend — simple, one file.
// React + Vite. Four tabs, each does one thing.
// GSAP motions on sidebar and tab switches, kept minimal.

import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { gsap } from 'gsap'
import exifr from 'exifr'
import LocationPicker from './components/LocationPicker.jsx'
import MeasureModal from './components/MeasureModal.jsx'
import AuthModal from './components/AuthModal.jsx'
import ProfileModal from './components/ProfileModal.jsx'
import ReportModal from './components/ReportModal.jsx'
import ScanIllustration from './components/ScanIllustration.jsx'
import uploadArt from './assets/illustrations/upload.svg'
import searchArt from './assets/illustrations/search.svg'
import offlineArt from './assets/illustrations/offline.svg'
import requestsArt from './assets/illustrations/requests.svg'
import matchesArt from './assets/illustrations/matches.svg'
import photoUploadArt from './assets/illustrations/photo-upload.svg'
import notSiteArt from './assets/illustrations/not-site.svg'
import needLocationArt from './assets/illustrations/need-location.svg'
import loadErrorArt from './assets/illustrations/load-error.svg'
import welcomeArt from './assets/illustrations/welcome.svg'
import signinArt from './assets/illustrations/signin.svg'
import { describeDims, fromMm, measuredQuantity, toMm } from './lib/measureMath.js'
import { createViewer, flyTo, setPins } from './lib/cesium.js'

const TOKEN_KEY = 'urbanmine_token'

// API reads VITE_API_BASE at build time. Empty string means dev mode,
// Vite proxy sends /api to :8000. Share builds bake the tunnel URL here.
const API = (typeof import.meta !== 'undefined' && import.meta.env && import.meta.env.VITE_API_BASE) || ''
// Where the globe looks before we know where you are. A view, never a location.
const WORLD_VIEW = { lat: 12, lng: 78, height: 20000000 }

// One device-location read per page load, shared by the upload form and the
// marketplace, so the browser only ever asks once.
let deviceLoc = null
function readDeviceLocation() {
  if (deviceLoc) return Promise.resolve(deviceLoc)
  if (typeof navigator === 'undefined' || !navigator.geolocation) {
    return Promise.reject(new Error('geolocation unavailable'))
  }
  return new Promise((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(
      (p) => {
        deviceLoc = { lat: +p.coords.latitude.toFixed(5), lng: +p.coords.longitude.toFixed(5) }
        resolve(deviceLoc)
      },
      reject,
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 60000 }
    )
  })
}

// Rough km between two points, for judging whether a photo's GPS tag is where
// the user actually is. Haversine, the same maths the backend ranks with.
function kmBetween(a, b) {
  const R = 6371
  const dLat = ((b.lat - a.lat) * Math.PI) / 180
  const dLng = ((b.lng - a.lng) * Math.PI) / 180
  const s =
    Math.sin(dLat / 2) ** 2 +
    Math.cos((a.lat * Math.PI) / 180) * Math.cos((b.lat * Math.PI) / 180) * Math.sin(dLng / 2) ** 2
  return 2 * R * Math.asin(Math.sqrt(s))
}

// MATERIAL_PAINT gives each material a color for dots and map pins
const MATERIAL_PAINT = {
  Wood: '#fbb833', Bricks: '#fa4d43', Metal: '#027b49', Doors: '#f19ec8', Windows: '#1f1f1f',
  Concrete: '#000000', Plywood: '#fbb833', Rebar: '#3d3d3d', Copper: '#b87333',
  Aluminium: '#a8a9ad', 'PVC Pipes': '#fafafa', Tiles: '#c96f2f', Marble: '#8e8e93',
  Glass: '#7dd3e0', Gypsum: '#e8e2d0', Sand: '#d4a017',
}

// boxColor maps a 0..1 confidence to a box colour, like Arduino / Edge Impulse
// live classification: green = sure, pink = guessing.
function boxColor(confidence) {
  const c = Number(confidence) || 0
  if (c >= 0.8) return '#00c853'
  if (c >= 0.6) return '#00b8d4'
  if (c >= 0.4) return '#ffb300'
  if (c >= 0.2) return '#ff6d00'
  return '#ff0976'
}

// TABS defines the 4 tabs: Upload, Marketplace, Smart Match, Requests
const TABS = [
  { id: 'upload', label: 'Upload + AI', short: 'Upload', title: 'Upload + AI', sub: 'Drop demolition photos. AI reads location and materials.' },
  { id: 'market', label: 'Marketplace', short: 'Market', title: 'Marketplace', sub: 'Search reclaimed materials nearby.' },
  { id: 'match', label: 'Smart Match', short: 'Match', title: 'Smart matching', sub: 'Rank listings by material, quantity, distance and condition.' },
  { id: 'requests', label: 'Requests', short: 'Requests', title: 'Buyer requests' },
]

// fmtINR converts a number to Indian rupees format like ₹1.5 lakh or ₹2 Cr.
// A cleared input makes Number('') = 0, so the guard keeps "₹NaN" off the page.
function fmtINR(n) {
  const v = Number(n)
  if (!Number.isFinite(v) || v < 0) return '₹0'
  if (v >= 10000000) return `₹${(v / 10000000).toFixed(2)} Cr`
  if (v >= 100000) return `₹${(v / 100000).toFixed(1)} lakh`
  return '₹' + v.toLocaleString('en-IN')
}

// What is doing the looking, in words a user would use. The backend reports
// the provider on /api/health, so the shell does not have to guess.
function aiLabel(health) {
  if (!health) return ''
  const who = health.ai && health.ai !== 'local' ? 'hosted AI' : 'local AI'
  return `${health.listings} listings · ${who}`
}

// useIsMobile follows the 900px breakpoint.
// CSS cannot swap the sidebar shell for the bottom-tab shell, so React
// picks one tree. The listener keeps it correct when the window resizes.
function useIsMobile() {
  const [mobile, setMobile] = useState(() =>
    typeof window !== 'undefined' && window.matchMedia('(max-width: 900px)').matches)
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 900px)')
    const onChange = (e) => setMobile(e.matches)
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])
  return mobile
}

// cropCanvas cuts a normalized box out of a loaded photo.
// bbox is 0..1, so the same numbers work on the preview and the original.
// The canvas keeps the box's own shape, so there are no gray bars and no
// extra scenery around the object.
function cropCanvas(img, bbox, maxSize, allowUpscale) {
  const w = img.naturalWidth
  const h = img.naturalHeight
  const [nx1, ny1, nx2, ny2] = bbox || [0, 0, 1, 1]
  // a hair of padding keeps the object from touching the frame edge
  const padX = (nx2 - nx1) * 0.03
  const padY = (ny2 - ny1) * 0.03
  const x1 = Math.max(0, (nx1 - padX) * w)
  const y1 = Math.max(0, (ny1 - padY) * h)
  const x2 = Math.min(w, (nx2 + padX) * w)
  const y2 = Math.min(h, (ny2 + padY) * h)
  const sw = Math.max(1, x2 - x1)
  const sh = Math.max(1, y2 - y1)
  // shrink big boxes; small boxes get a little upscale so they stay visible
  let scale = Math.min(1, maxSize / Math.max(sw, sh))
  if (allowUpscale) scale = Math.max(scale, Math.min(3, 600 / Math.max(sw, sh)))
  const cw = Math.max(1, Math.round(sw * scale))
  const ch = Math.max(1, Math.round(sh * scale))
  const c = document.createElement('canvas')
  c.width = cw
  c.height = ch
  c.getContext('2d').drawImage(img, x1, y1, sw, sh, 0, 0, cw, ch)
  return c
}

// HighlightedPhoto draws a confidence-coloured box for every detection
// directly on the photo, like Arduino Vision / Edge Impulse overlay.
// bbox is 0..1. Clicking or hovering a box selects that detection.
function HighlightedPhoto({ src, detections, activeIndex, onSelect, alt }) {
  return (
    <div className="photo-highlight-wrap">
      <img className="photo-highlight-img" src={src} alt={alt || 'Site photo with detections highlighted'} />
      {(detections || []).map((d, i) => {
        if (!d.bbox) return null
        const [x1, y1, x2, y2] = d.bbox
        const color = boxColor(d.confidence)
        const isActive = activeIndex === i
        const dimmed = activeIndex != null && !isActive
        return (
          <button
            key={i}
            type="button"
            className={isActive ? 'box-highlight active' : 'box-highlight'}
            style={{
              left: `${x1 * 100}%`, top: `${y1 * 100}%`,
              width: `${(x2 - x1) * 100}%`, height: `${(y2 - y1) * 100}%`,
              borderColor: color,
              opacity: dimmed ? 0.45 : 1,
              zIndex: isActive ? 4 : 2,
            }}
            onClick={(e) => { e.preventDefault(); e.stopPropagation(); onSelect && onSelect(isActive ? null : i) }}
            onMouseEnter={() => onSelect && onSelect(i)}
            onMouseLeave={() => onSelect && onSelect(null)}
            aria-label={`${d.material} detected, ${d.confidence != null ? Math.round(d.confidence * 100) : ''} percent`}
          >
            <span className="box-label" style={{ background: color }}>
              {d.material}{d.confidence != null ? ` ${Math.round(d.confidence * 100)}%` : ''}
            </span>
          </button>
        )
      })}
    </div>
  )
}

// CropThumb shows only the detected object, cut from the uploaded photo.
// No bbox means a color-only hit, so the whole frame is the only evidence.
function CropThumb({ src, bbox, alt, onOpen }) {
  const [url, setUrl] = useState('')

  useEffect(() => {
    if (!src) { setUrl(''); return }
    let alive = true
    const img = new Image()
    img.onload = () => {
      if (!alive) return
      try {
        const c = cropCanvas(img, bbox, 480, true)
        setUrl(c.toDataURL('image/jpeg', 0.86))
      } catch { setUrl('') }
    }
    img.onerror = () => { if (alive) setUrl('') }
    // canvas needs this when the photo is served from another origin
    img.crossOrigin = 'anonymous'
    img.src = src
    return () => { alive = false }
  }, [src, bbox])

  if (!url) return (
    <button type="button" className="det-crop-btn" onClick={onOpen} aria-label={`${alt}. Open object crop`}>
      <div className="det-crop det-crop-empty" aria-hidden="true" />
    </button>
  )
  return (
    <button type="button" className="det-crop-btn" onClick={onOpen} aria-label={`${alt}. Open object crop`}>
      <img className="det-crop" src={url} alt={alt} title={alt} />
    </button>
  )
}

// CropViewer opens on the object itself, cut from the photo.
// "Show in photo" switches to the whole frame with the box drawn, for context.
function CropViewer({ src, bbox, material, pct, confidence, onClose }) {
  // view is 'object' (tight crop) or 'photo' (full frame + box)
  const [view, setView] = useState('object')
  // objectUrl is the enlarged cutout of the detected box
  const [objectUrl, setObjectUrl] = useState('')
  // confidence is 0..1; pct is 0..100 (share shown in list). Either may be absent.
  const conf = confidence != null ? Number(confidence) : pct != null ? Number(pct) / 100 : 0
  const boxCol = boxColor(conf)

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  useEffect(() => {
    if (!src) { setObjectUrl(''); return }
    let alive = true
    const img = new Image()
    img.onload = () => {
      if (!alive) return
      try {
        const c = cropCanvas(img, bbox, 1400, true)
        setObjectUrl(c.toDataURL('image/jpeg', 0.9))
      } catch { setObjectUrl('') }
    }
    img.onerror = () => { if (alive) setObjectUrl('') }
    // canvas needs this when the photo is served from another origin
    img.crossOrigin = 'anonymous'
    img.src = src
    return () => { alive = false }
  }, [src, bbox])

  const [x1, y1, x2, y2] = bbox || [0, 0, 1, 1]
  return (
    <div className="crop-modal" role="dialog" aria-modal="true" aria-label={`Detected ${material} object`} onClick={onClose}>
      <div className="crop-view" onClick={e => e.stopPropagation()}>
        {view === 'object' ? (
          <div className="crop-stage">
            {objectUrl
              ? <img className="crop-object" src={objectUrl} alt={`Cropped ${material} detected in the photo`} />
              : <span className="crop-loading">Cutting the object…</span>}
          </div>
        ) : (
          <div className="crop-frame">
            <img src={src} alt={`Full photo with the ${material} detection highlighted`} />
            {bbox && (
              <span className="crop-box" style={{
                left: `${x1 * 100}%`, top: `${y1 * 100}%`,
                width: `${(x2 - x1) * 100}%`, height: `${(y2 - y1) * 100}%`,
                borderColor: boxCol,
              }}>
                <span className="box-label" style={{ background: boxCol }}>
                  {material}{conf ? ` ${Math.round(conf * 100)}%` : ''}
                </span>
              </span>
            )}
          </div>
        )}
        <div className="crop-view-bar">
          <span>
            {view === 'object'
              ? <>Detected object · <b>{material}</b>{pct != null ? ` · ${pct}% match` : ''}</>
              : <>AI saw this area for <b>{material}</b></>}
          </span>
          <span className="crop-actions">
            {bbox && (
              <button type="button" className="crop-toggle" onClick={() => setView(v => v === 'object' ? 'photo' : 'object')}>
                {view === 'object' ? 'Show in photo' : 'Show object'}
              </button>
            )}
            <button type="button" className="crop-close" onClick={onClose}>Close</button>
          </span>
        </div>
      </div>
    </div>
  )
}

export default function App() {
  // tab is which tab is currently open
  const [tab, setTab] = useState('upload')
  // health is the backend status from /api/health
  const [health, setHealth] = useState(null)
  // auth holds { token, user } when signed in
  const [auth, setAuth] = useState(null)
  const [authModal, setAuthModal] = useState({ open: false, reason: '' })
  const [profileOpen, setProfileOpen] = useState(false)

  // on load, check if backend is alive and verify any saved JWT
  useEffect(() => {
    fetch(`${API}/api/health`).then(r => r.json()).then(j => setHealth(j)).catch(() => {})
    const token = typeof window !== 'undefined' ? window.localStorage.getItem(TOKEN_KEY) : null
    if (!token) return
    fetch(`${API}/api/auth/me`, { headers: { Authorization: `Bearer ${token}` } })
      .then(r => (r.ok ? r.json() : Promise.reject(r.status)))
      .then(j => {
        if (j?.user) setAuth({ token, user: j.user })
      })
      .catch(() => {
        window.localStorage.removeItem(TOKEN_KEY)
        setAuth(null)
      })
  }, [])

  const openAuth = (reason = '') => setAuthModal({ open: true, reason })
  const handleAuthSuccess = (payload) => {
    if (typeof window !== 'undefined') window.localStorage.setItem(TOKEN_KEY, payload.token)
    setAuth({ token: payload.token, user: payload.user })
    setAuthModal({ open: false, reason: '' })
  }
  const logout = () => {
    if (typeof window !== 'undefined') window.localStorage.removeItem(TOKEN_KEY)
    setAuth(null)
    setProfileOpen(false)
  }
  const handleUserChange = (user) => {
    if (user) setAuth(prev => (prev ? { ...prev, user } : prev))
  }
  const handleSession = (token, user) => {
    if (typeof window !== 'undefined' && token) window.localStorage.setItem(TOKEN_KEY, token)
    setAuth(prev => (prev ? { token: token || prev.token, user: user || prev.user } : prev))
  }
  const handleUnauthorized = (reason = 'Your session expired. Sign in again.') => {
    logout()
    openAuth(reason)
  }

  // GSAP: sidebar animation on load, card feedback on tab switch.
  // Skipped entirely under prefers-reduced-motion.
  const pageRef = useRef(null)
  const reduceMotion = () =>
    typeof window !== 'undefined' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches

  useLayoutEffect(() => {
    if (reduceMotion()) return
    const ctx = gsap.context(() => {
      gsap.fromTo('.side-brand, .snav, .m-top, .mtab',
        { x: -14, opacity: 0 },
        { x: 0, opacity: 1, duration: 0.6, stagger: 0.05, ease: 'power3.out', clearProps: 'transform,opacity' })
    }, pageRef)
    return () => ctx.revert()
  }, [])

  useLayoutEffect(() => {
    if (reduceMotion()) return
    const ctx = gsap.context(() => {
      gsap.fromTo('.tab-panel .bezel',
        { y: 16, opacity: 0 },
        { y: 0, opacity: 1, duration: 0.5, stagger: 0.06, ease: 'power3.out', clearProps: 'transform,opacity' })
    }, pageRef)
    return () => ctx.revert()
  }, [tab])

  const active = TABS.find(t => t.id === tab) || TABS[0]
  const isMobile = useIsMobile()

  // Phones get the brand bar and bottom tab bar. Laptops keep the sidebar.
  // Same panels, same API calls, only the shell changes.
  if (isMobile) {
    return (
      <div className="shell m-shell" ref={pageRef}>
        <a className="skip" href="#main">Skip to content</a>

        <header className="m-top">
          <div className="mark">UM</div>
          <div className="m-title">
            <div className="m-brand">UrbanMine · {active.title}</div>
            {active.sub && <div className="m-sub">{active.sub}</div>}
          </div>
          <span className={health ? 'dot ok' : 'dot bad'} title="Backend status" />
          {auth ? (
            <>
              <button type="button" className="m-auth-btn" onClick={() => setProfileOpen(true)} title={`Account: ${auth.user.email}`}>
                {auth.user.name}
              </button>
              <button type="button" className="m-auth-btn" onClick={logout} title="Log out">
                Log Out
              </button>
            </>
          ) : (
            <button type="button" className="m-auth-btn" onClick={() => openAuth()}>
              Sign In
            </button>
          )}
        </header>

        <main className="page m-page" id="main">
          <div className="tab-panel" key={tab} role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
            {tab === 'upload' && <UploadPanel auth={auth} onRequireAuth={openAuth} onUnauthorized={handleUnauthorized} onGoMarket={() => setTab('market')} />}
            {tab === 'market' && <MarketPanel auth={auth} onRequireAuth={openAuth} onUnauthorized={handleUnauthorized} onGoUpload={() => setTab('upload')} />}
            {tab === 'match' && <MatchPanel />}
            {tab === 'requests' && <RequestsPanel auth={auth} onRequireAuth={openAuth} onUnauthorized={handleUnauthorized} />}
          </div>
        </main>

        <footer className="foot mono m-foot">
          {aiLabel(health) || 'connecting…'}
        </footer>

        <nav className="m-tabs" role="tablist" aria-label="Marketplace sections">
          {TABS.map((t, i) => (
            <button key={t.id} role="tab" id={`tab-${t.id}`} aria-controls={`panel-${t.id}`} aria-selected={tab === t.id} className={tab === t.id ? 'mtab active' : 'mtab'} onClick={() => setTab(t.id)}>
              <span className="num">{i + 1}</span>{t.short}
            </button>
          ))}
        </nav>
        {authModal.open && (
          <AuthModal
            apiBase={API}
            reason={authModal.reason}
            onSuccess={handleAuthSuccess}
            onClose={() => setAuthModal({ open: false, reason: '' })}
          />
        )}
        {profileOpen && auth && (
          <ProfileModal
            apiBase={API}
            token={auth.token}
            user={auth.user}
            onSession={handleSession}
            onUserChange={handleUserChange}
            onLogout={logout}
            onClose={() => setProfileOpen(false)}
          />
        )}
      </div>
    )
  }

  return (
    <div className="shell" ref={pageRef}>
      <a className="skip" href="#main">Skip to content</a>

      {/* Sidebar on desktop, shows tabs and match formula */}
      <aside className="side">
        <div className="side-brand">
          <div className="mark">UM</div>
          <div>
            <div className="side-brand-name">UrbanMine</div>
            <div className="side-brand-sub">Demolition → reuse</div>
          </div>
        </div>
        <div className="side-label">Workspace</div>
        <nav className="side-nav" role="tablist" aria-label="Marketplace sections">
          {TABS.map((t, i) => (
            <button key={t.id} role="tab" id={`tab-${t.id}`} aria-controls={`panel-${t.id}`} aria-selected={tab === t.id} className={tab === t.id ? 'snav active' : 'snav'} onClick={() => setTab(t.id)}>
              <span className="n">{i + 1}</span>{t.label}
            </button>
          ))}
        </nav>
        <div className="side-status">
          <span className={health ? 'dot ok' : 'dot bad'} />
          {aiLabel(health) || 'connecting…'}
        </div>
      </aside>

      {/* Main content area */}
      <div className="main">
        <header className="topbar">
          <div>
            <h1>{active.title}</h1>
            {active.sub && <p>Turn demolition waste into revenue. {active.sub}</p>}
          </div>
          <div className="spacer" />
          <div className="status-pill">
            <span className={health ? 'dot ok' : 'dot bad'} />
            {aiLabel(health) || 'connecting…'}
          </div>
          <div className="auth-pill">
            {auth ? (
              <>
                <span className="auth-user" title={auth.user.email}>{auth.user.name}</span>
                <button type="button" className="cta ghost sm" onClick={() => setProfileOpen(true)}>Profile</button>
                <button type="button" className="cta ghost sm" onClick={logout}>Log Out</button>
              </>
            ) : (
              <button type="button" className="cta sm" onClick={() => openAuth()}>Sign In</button>
            )}
          </div>
        </header>

        <main className="page" id="main">
          <div className="tab-panel" key={tab} role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
            {tab === 'upload' && <UploadPanel auth={auth} onRequireAuth={openAuth} onUnauthorized={handleUnauthorized} onGoMarket={() => setTab('market')} />}
            {tab === 'market' && <MarketPanel auth={auth} onRequireAuth={openAuth} onUnauthorized={handleUnauthorized} onGoUpload={() => setTab('upload')} />}
            {tab === 'match' && <MatchPanel />}
            {tab === 'requests' && <RequestsPanel auth={auth} onRequireAuth={openAuth} onUnauthorized={handleUnauthorized} />}
          </div>
        </main>

      </div>
      {authModal.open && (
        <AuthModal
          apiBase={API}
          reason={authModal.reason}
          onSuccess={handleAuthSuccess}
          onClose={() => setAuthModal({ open: false, reason: '' })}
        />
      )}
      {profileOpen && auth && (
        <ProfileModal
          apiBase={API}
          token={auth.token}
          user={auth.user}
          onSession={handleSession}
          onUserChange={handleUserChange}
          onLogout={logout}
          onClose={() => setProfileOpen(false)}
        />
      )}
    </div>
  )
}

// SizeBlock is how a detection becomes a measured lot. The photo ruler sets
// length and width; what a camera cannot see (a pile's height, a sack's weight,
// a count of doors) is typed here. Inputs are uncontrolled and keyed by value,
// so typing never fights the re-render.
function SizeBlock({ d, unit, onUnit, onChange, onMeasure }) {
  const mode = d.mode || 'area'
  const dims = d.dims || {}
  const qty = measuredQuantity(mode, dims)
  const showUnit = mode === 'area' || mode === 'volume' || mode === 'length'
  const summary = describeDims(mode, dims)

  const num = (key, label, value, step) => (
    <label>{label} ({unit})
      <input
        key={`${key}-${unit}-${value}`}
        type="number" min="0" step={step || '0.1'} inputMode="decimal"
        defaultValue={value}
        onBlur={e => onChange({ ...dims, [`${key}_mm`]: toMm(e.target.value, unit) })}
        onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }}
      />
    </label>
  )

  return (
    <div className="measure">
      <div className="measure-head">
        <span className="mono small">SIZE</span>
        <span className={summary ? 'measure-sum ok' : 'measure-sum'}>{summary || 'not measured'}</span>
        {showUnit && (
          <div className="unit-toggle" role="group" aria-label="Dimension units">
            <button type="button" className={unit === 'ft' ? 'on' : ''} aria-pressed={unit === 'ft'} onClick={() => onUnit('ft')}>ft</button>
            <button type="button" className={unit === 'm' ? 'on' : ''} aria-pressed={unit === 'm'} onClick={() => onUnit('m')}>m</button>
          </div>
        )}
      </div>

      {mode === 'weight' && (
        <label className="measure-one">Weight (kg)
          <input type="number" min="0" step="0.5" inputMode="decimal" defaultValue={dims.kg || ''}
            onBlur={e => onChange({ ...dims, kg: Number(e.target.value) || 0 })}
            onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }} />
        </label>
      )}

      {mode === 'pieces' && (
        <label className="measure-one">Pieces
          <input type="number" min="0" step="1" inputMode="numeric" defaultValue={dims.pieces || ''}
            onBlur={e => onChange({ ...dims, pieces: Number(e.target.value) || 0 })}
            onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }} />
        </label>
      )}

      {showUnit && (
        <>
          <div className="measure-row">
            {num('length', 'Length', fromMm(dims.length_mm, unit))}
            {mode !== 'length' && num('width', 'Width', fromMm(dims.width_mm, unit))}
            {mode === 'volume' && num('height', 'Height', fromMm(dims.height_mm, unit))}
          </div>
          <div className="measure-actions">
            <button type="button" className="cta ghost sm" onClick={onMeasure}>📏 Measure on photo</button>
            {qty != null
              ? <span className="mono small measure-qty">= {qty} {d.unit}</span>
              : <span className="mono small muted">AI guessed {d.quantity} {d.unit} from the photo</span>}
          </div>
        </>
      )}
    </div>
  )
}

// ============================================================
// 1 · Upload + AI panel
// ============================================================
function UploadPanel({ auth, onRequireAuth, onUnauthorized, onGoMarket }) {
  // file is the photo user dropped
  const [file, setFile] = useState(null)
  // preview is the image shown on screen before upload
  const [preview, setPreview] = useState(null)
  // zoom holds the detection whose full photo is open
  const [zoom, setZoom] = useState(null)
  // measuring is the detection whose ruler is open
  const [measuring, setMeasuring] = useState(null)
  // calib is the photo's scale, kept so every detection uses one calibration
  const [calib, setCalib] = useState(null)
  // dimUnit is how manual dimensions are typed
  const [dimUnit, setDimUnit] = useState('ft')
  // dets is the list of materials AI found
  const [dets, setDets] = useState([])
  // showBoxes toggles the Arduino-style highlights on the photo
  const [showBoxes, setShowBoxes] = useState(true)
  // activeDet is the detection currently highlighted (hover in list or on photo)
  const [activeDet, setActiveDet] = useState(null)
  // others is things that are NOT construction (bedsheet, person, clothes)
  const [others, setOthers] = useState([])
  // isSite tells if photo looks like construction site
  const [isSite, setIsSite] = useState(true)
  // loading is true while AI is thinking
  const [loading, setLoading] = useState(false)
  // model is which AI model was used
  const [model, setModel] = useState('')
  // verification is the checked / rejected / kept counter from the backend
  const [verification, setVerification] = useState(null)
  // imageUrl is the saved photo URL the backend returns for this upload
  const [imageUrl, setImageUrl] = useState('')
  // thumbUrl is the small copy the feed shows
  const [thumbUrl, setThumbUrl] = useState('')
  // form has lat, lng, address, contractor.
  // no default point: "no location" is a real answer until the user sets one.
  const [form, setForm] = useState({ lat: null, lng: null, address: '', contractor: auth?.user?.name || '' })
  useEffect(() => {
    if (auth?.user?.name) {
      setForm(s => (s.contractor ? s : { ...s, contractor: auth.user.name }))
    }
  }, [auth?.user?.name])
  // locSource says where location came from (photo EXIF, map, GPS, preset)
  const [locSource, setLocSource] = useState('')
  // saved is listings already published
  const [saved, setSaved] = useState([])
  // error shows error message
  const [error, setError] = useState('')
  // materialMeta is /api/materials, used only to show the Bengaluru retail range
  // beside the rate, so the number stops looking arbitrary
  const [materialMeta, setMaterialMeta] = useState({})
  // phase is idle | exif | detect | done
  const [phase, setPhase] = useState('idle')
  // exifNote is message about GPS found or not found
  const [exifNote, setExifNote] = useState('')
  // preppedRef holds the shrunk photo blob
  const preppedRef = useRef(null)
  // photoGps is a GPS tag found in the photo. It is only adopted when it agrees
  // with where this device is, because a downloaded photo carries a tag from
  // wherever it was taken, and that used to publish an address the user was not at.
  const [photoGps, setPhotoGps] = useState(null)
  // saving is keyed by detection index. One tap publishes once: a double tap
  // used to create the same lot twice because nothing blocked the second call.
  const [saving, setSaving] = useState({})

  // when component unmounts, revoke preview URL to free memory
  useEffect(() => () => { setPreview(p => { if (p) URL.revokeObjectURL(p); return null }) }, [])

  useEffect(() => {
    fetch(`${API}/api/materials`)
      .then(r => r.json())
      .then(list => setMaterialMeta(Object.fromEntries(list.map(m => [m.name, m]))))
      .catch(() => {})
  }, [])

  // Ask the device where we are as soon as this tab opens, so publishing lists
  // the site where the user actually is instead of leaving no point and letting
  // the server fall back to a city.
  useEffect(() => {
    let live = true
    readDeviceLocation()
      .then((p) => {
        if (!live) return
        setForm(s => (s.lat == null && s.lng == null ? { ...s, lat: p.lat, lng: p.lng } : s))
        setLocSource(prev => prev || 'device GPS')
      })
      .catch(() => {})
    return () => { live = false }
  }, [])

  // shrink photo to max 1600px before upload
  // phone photos are 5-15MB, we make them smaller so upload is fast
  const prepImage = (f) => new Promise((resolve) => {
    const url = URL.createObjectURL(f)
    const img = new Image()
    img.onload = () => {
      try {
        const max = 1600
        const scale = Math.min(1, max / Math.max(img.width, img.height))
        const c = document.createElement('canvas')
        c.width = Math.max(1, Math.round(img.width * scale))
        c.height = Math.max(1, Math.round(img.height * scale))
        c.getContext('2d').drawImage(img, 0, 0, c.width, c.height)
        URL.revokeObjectURL(url)
        c.toBlob((b) => resolve(b || f), 'image/jpeg', 0.85)
      } catch { URL.revokeObjectURL(url); resolve(f) }
    }
    img.onerror = () => { URL.revokeObjectURL(url); resolve(null) }
    img.src = url
  })

  // update location when LocationPicker changes.
  // null lat/lng means the user picked "no location", so it must be kept as null.
  const setLoc = (patch) => {
    setForm(s => ({
      ...s,
      ...('lat' in patch ? { lat: patch.lat } : {}),
      ...('lng' in patch ? { lng: patch.lng } : {}),
      ...('address' in patch ? { address: patch.address } : {}),
    }))
    if ('source' in patch) setLocSource(patch.source || '')
  }

  // send photo to backend /api/analyze
  const runAnalyze = async (f, plat, plng, paddr) => {
    const fd = new FormData()
    fd.append('file', f, 'photo.jpg')
    // only send a point when one exists; the backend keeps its own default otherwise
    if (plat != null && plng != null) { fd.append('lat', plat); fd.append('lng', plng) }
    fd.append('address', paddr || '')
    try {
      const r = await fetch(`${API}/api/analyze`, { method: 'POST', body: fd })
      const j = await r.json()
      if (j.error) { setError(j.error) }
      else {
        setDets(j.detections || [])
        setModel(j.model || '')
        setVerification(j.verification || null)
        setImageUrl(j.image_url || '')
        setThumbUrl(j.thumb_url || '')
        setOthers(j.non_construction || [])
        setIsSite(j.is_construction_site !== false)
        // On a phone the verify column sits below the photo. Jump to it, so the
        // result is not something the user has to go looking for.
        if (typeof window !== 'undefined' && window.matchMedia('(max-width: 900px)').matches) {
          requestAnimationFrame(() => document.getElementById('verify-card')?.scrollIntoView({ behavior: 'smooth', block: 'start' }))
        }
      }
    } catch { setError('Analysis failed. Check the connection, then tap Re-analyse. The photo is kept.') }
    setLoading(false); setPhase('done')
  }

  // called when user drops or selects a photo
  const onFile = async (f) => {
    if (!f) return
    setPreview(prev => { if (prev) URL.revokeObjectURL(prev); return URL.createObjectURL(f) })
    setFile(f); setDets([]); setOthers([]); setIsSite(true); setSaved([]); setError(''); setModel(''); setVerification(null); setImageUrl(''); setThumbUrl(''); setCalib(null); setActiveDet(null); setShowBoxes(true)
    setLoading(true); setPhase('exif'); setExifNote('')
    let plat = form.lat, plng = form.lng
    let hasGps = false
    setPhotoGps(null)
    try {
      // exifr reads GPS from photo metadata
      const g = await exifr.gps(f)
      if (g && g.latitude && g.longitude) {
        const gps = { lat: +g.latitude.toFixed(5), lng: +g.longitude.toFixed(5) }
        // Where this device is, when we already know it. A photo taken here keeps
        // its (more precise) tag. A photo taken somewhere else does not get to
        // move the listing to an address the user is not standing at.
        const mine = await readDeviceLocation().catch(() => null)
        const away = mine ? kmBetween(mine, gps) : 0
        if (mine && away > 25) {
          setPhotoGps(gps)
          setExifNote(`This photo's GPS tag is ${Math.round(away)} km away, so the listing uses your location. Tap "Use photo GPS" if that tag is the real site.`)
        } else {
          hasGps = true
          plat = gps.lat; plng = gps.lng
          setForm(s => ({ ...s, lat: plat, lng: plng }))
          setLocSource('photo EXIF')
          setExifNote(`GPS found in photo → ${plat.toFixed(4)}, ${plng.toFixed(4)}`)
        }
      }
    } catch { /* no readable metadata: handled below */ }

    // Camera capture and chat apps strip the GPS tag, so a photo with no tag
    // still gets a point from the device. A location the user already picked wins.
    if (!hasGps && form.lat == null && form.lng == null) {
      if (navigator.geolocation) {
        setExifNote('No GPS tag in this photo. Asking this device for its location…')
        navigator.geolocation.getCurrentPosition(
          (p) => {
            const lat = +p.coords.latitude.toFixed(5), lng = +p.coords.longitude.toFixed(5)
            // ignore the answer if the photo was published from elsewhere meanwhile
            setForm(s => (s.lat == null && s.lng == null ? { ...s, lat, lng } : s))
            setLocSource('device GPS')
            setExifNote(`No GPS tag in photo. Used this device → ${lat.toFixed(4)}, ${lng.toFixed(4)}`)
          },
          () => setExifNote('No GPS tag in this photo and device location is blocked. Set the site below.'),
          { timeout: 10000, maximumAge: 300000 }
        )
      } else {
        setExifNote('No GPS tag in this photo. Set the site below.')
      }
    }
    setPhase('detect')
    const blob = await prepImage(f)
    if (!blob) { setError("Couldn't read that photo. Please use JPG or PNG."); setLoading(false); setPhase('idle'); return }
    preppedRef.current = blob
    await runAnalyze(blob, plat, plng, form.address)
  }

  // re-run AI on same photo
  const reanalyse = () => {
    if (!file) { setError('Drop a demolition photo first.'); return }
    setError(''); setLoading(true); setPhase('detect')
    runAnalyze(preppedRef.current || file, form.lat, form.lng, form.address)
  }

  // change one field of one detection (qty, unit, condition, price)
  const updateDet = (i, k, v) => setDets(d => d.map((x, j) => j === i ? { ...x, [k]: v } : x))

  // condition is a guess from the photo, so a new condition re-prices the rate.
  // A rate the contractor has typed (one that no longer equals the old tier) is kept.
  const setDetCondition = (i, condition) => setDets(ds => ds.map((d, j) => {
    if (j !== i) return d
    const tiers = d.price_by_condition
    const untouched = tiers && Number(d.suggested_price_per_unit) === tiers[d.condition]
    const rate = tiers?.[condition]
    return { ...d, condition, ...(untouched && rate != null ? { suggested_price_per_unit: rate } : {}) }
  }))

  // a measured size replaces the coverage guess for that one material
  const applyDims = (i, dims) => {
    setDets(ds => ds.map((d, j) => {
      if (j !== i) return d
      const q = measuredQuantity(d.mode || 'area', dims)
      return { ...d, dims, ...(q != null ? { quantity: q } : {}) }
    }))
  }

  // send confirmed detection to backend to create listing
  const confirm = async (d, i) => {
    if (saving[i]) return
    if (!auth?.token) {
      onRequireAuth('Sign in or create an account to publish listings.')
      return
    }
    // a cleared field is NaN, and the API refuses that with a 422. Catch it here
    // with a sentence instead of a generic "could not save".
    const qty = Number(d.quantity)
    const rate = Number(d.suggested_price_per_unit)
    if (!Number.isFinite(qty) || qty <= 0) {
      setError('Quantity has to be a number above zero before publishing.')
      return
    }
    if (!Number.isFinite(rate) || rate < 0) {
      setError('Rate has to be a number. Zero is allowed for a free pickup.')
      return
    }
    setError('')
    setSaving(s => ({ ...s, [i]: true }))
    const body = {
      material: d.material, quantity: qty, unit: d.unit,
      condition: d.condition, price_per_unit: rate,
      lat: form.lat == null ? null : Number(form.lat),
      lng: form.lng == null ? null : Number(form.lng),
      address: form.address, contractor: form.contractor,
      title: `${d.material} — ${qty} ${d.unit}`,
      description: `Detected by AI from a site photo (${Math.round(d.confidence * 100)}% match). Condition is the seller's estimate.`,
      confidence: d.confidence,
      image_url: imageUrl || null,
      thumb_url: thumbUrl || null,
      bbox: d.bbox || null,
      dimensions: d.dims || null,
      dimensions_label: describeDims(d.mode || 'area', d.dims) || null,
    }
    try {
      const r = await fetch(`${API}/api/listings`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${auth.token}` },
        body: JSON.stringify(body),
      })
      if (r.status === 401) { onUnauthorized('Sign in to publish listings.'); return }
      if (!r.ok) { setError('Could not save that listing. Please try again.'); return }
      const j = await r.json()
      setSaved(s => [...s, j])
    } catch {
      setError('Could not reach the server. That listing was not saved.')
    } finally {
      setSaving(s => { const next = { ...s }; delete next[i]; return next })
    }
  }

  const step = saved.length ? 2 : file ? 1 : 0
  const [showWelcome, setShowWelcome] = useState(true)

  return (
    <div className="grid2">
      <div className="card bezel">
        <div className="card-in">
          {showWelcome && (
            <div className="welcome-card">
              <img className="welcome-ill" src={welcomeArt} alt="" aria-hidden="true" />
              <div>
                <b>Welcome to UrbanMine</b>
                <span className="muted small">Turn demolition waste into revenue. Start with a site photo.</span>
              </div>
              <button type="button" className="cta ghost sm" onClick={() => setShowWelcome(false)}>Got it</button>
            </div>
          )}
          <h2>1 · Site photo</h2>
          <p className="muted">Drop a demolition photo. The AI reads the <b>location from the photo itself</b> (GPS tag), falls back to this device when the photo has none, and detects materials. You verify.</p>
          <div className="steps" aria-label="Progress">
            {['Photo', 'AI review', 'Published'].map((s, i) => (
              <div key={s} className={i < step ? 'step done' : i === step ? 'step on' : 'step'}>{i < step ? '✓ ' : ''}{s}</div>
            ))}
          </div>
          {preview ? (
            <div className="photo-area" onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); onFile(e.dataTransfer.files[0]) }}>
              {showBoxes && dets.length > 0 ? (
                <HighlightedPhoto
                  src={preview}
                  detections={dets}
                  activeIndex={activeDet}
                  onSelect={setActiveDet}
                  alt="Demolition site preview with detected materials highlighted"
                />
              ) : (
                <div className="photo-highlight-wrap">
                  <img className="photo-highlight-img" src={preview} alt="Demolition site preview" />
                </div>
              )}
              <div className="photo-toolbar">
                {dets.length > 0 ? (
                  <>
                    <button type="button" className="box-toggle" aria-pressed={showBoxes} onClick={() => setShowBoxes(v => !v)}>
                      {showBoxes ? '■ Boxes on' : '□ Boxes off'}
                    </button>
                    <div className="box-legend" aria-label="Confidence colours">
                      <span><i style={{ background: '#00c853' }} /> ≥80%</span>
                      <span><i style={{ background: '#00b8d4' }} /> 60–80</span>
                      <span><i style={{ background: '#ffb300' }} /> 40–60</span>
                      <span><i style={{ background: '#ff6d00' }} /> 20–40</span>
                      <span><i style={{ background: '#ff0976' }} /> &lt;20</span>
                    </div>
                  </>
                ) : (
                  <span className="mono small muted">Boxes appear here when AI finds something.</span>
                )}
                <label className="box-change">
                  Change photo
                  <input type="file" accept="image/*" className="visually-hidden" onChange={e => onFile(e.target.files[0])} aria-label="Change demolition site photo" />
                </label>
              </div>
            </div>
          ) : (
            <label className="drop" onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); onFile(e.dataTransfer.files[0]) }}>
              <input type="file" accept="image/*" className="visually-hidden" onChange={e => onFile(e.target.files[0])} aria-label="Upload demolition site photo" />
              <div className="drop-empty"><img className="empty-ill" src={photoUploadArt} alt="" aria-hidden="true" /><b>Drop photo / click to browse</b><span>JPG, PNG — site, pile, interior</span></div>
            </label>
          )}
          <div className="snap-row">
            <label className="cta sm">📷 Snap with camera<input type="file" accept="image/*" capture="environment" className="visually-hidden" onChange={e => e.target.files[0] && onFile(e.target.files[0])} aria-label="Take a site photo" /></label>
            <span className="mono small muted">mobile: rear camera · GPS tag auto-read</span>
          </div>
          {loading && (
            <div className="think-wrap">
              <ScanIllustration />
              <div className="think" role="status" aria-label="AI thinking">
                <div>{phase === 'exif' ? <span className="spin" /> : '✓ '}Photo location{exifNote && phase !== 'exif' ? ` — ${exifNote}` : '…'}</div>
                <div>{phase === 'detect' ? <span className="spin" /> : phase === 'done' ? '✓ ' : '· '}Material detection (Wood · Bricks · Metal · Doors · Windows · Concrete)</div>
              </div>
            </div>
          )}
          {!loading && exifNote && <div className="mono small muted">{exifNote}</div>}
          {photoGps && (
            <button className="cta ghost sm" onClick={() => {
              setForm(s => ({ ...s, lat: photoGps.lat, lng: photoGps.lng }))
              setLocSource('photo EXIF')
              setExifNote(`Using the photo's GPS → ${photoGps.lat.toFixed(4)}, ${photoGps.lng.toFixed(4)}`)
              setPhotoGps(null)
            }}>Use photo GPS</button>
          )}
          <h2>2 · Site location</h2>
          <LocationPicker lat={form.lat} lng={form.lng} address={form.address} source={locSource} onChange={setLoc} />
          <div className="frow">
            <label>Address (auto-filled, editable)<input value={form.address} onChange={e => setForm({ ...form, address: e.target.value })} /></label>
            <label>Contractor<input value={form.contractor} placeholder="Your company" onChange={e => setForm({ ...form, contractor: e.target.value })} /></label>
          </div>
          <button className="cta" onClick={reanalyse} disabled={loading || !file}>{loading ? 'AI thinking…' : 'Re-analyse photo'}<span className="cta-ic">↗</span></button>
          {error && (
            <div className="err empty-ill-wrap" role="alert">
              <img className="empty-ill" src={offlineArt} alt="" aria-hidden="true" />
              {error}
            </div>
          )}
          {model && <div className="mono small">model: {model}</div>}
          {verification && (
            <div className="mono small">
              {verification.checked > 0
                ? `AI checked ${verification.checked} object${verification.checked === 1 ? '' : 's'} · ${verification.rejected} rejected · ${verification.kept} listed`
                : 'AI found no objects to check.'}
            </div>
          )}
          {saved.length > 0 && (
            <div className="ok-box" role="status">
              ✓ {saved.length} listing{saved.length === 1 ? '' : 's'} published.
              <div className="ok-act"><button type="button" className="cta sm" onClick={onGoMarket}>See it in Marketplace</button></div>
            </div>
          )}
        </div>
      </div>

      <div className="card bezel" id="verify-card">
        <div className="card-in">
          <h2>3 · Verify & publish {dets.length ? `· ${dets.length}` : ''}</h2>
          {loading && <div className="skel"><i /><i /><i /></div>}
          {!loading && dets.length === 0 && !error && (
            <div className="empty empty-ill-wrap">
              <img className="empty-ill" src={uploadArt} alt="" aria-hidden="true" />
              Drop a photo on the left. Analysis starts automatically.<br />Site photos yield materials; anything else gets flagged as non-construction.
            </div>
          )}
          {!loading && phase === 'done' && !isSite && (
            <div className="err empty-ill-wrap" role="alert"><img className="empty-ill" src={notSiteArt} alt="" aria-hidden="true" />Doesn't look like a construction site. No reusable materials found.</div>
          )}
          {!loading && others.length > 0 && (
            <div className="noncon">
              <div className="noncon-head">Not construction-related: excluded from listings</div>
              {others.map((o, i) => (
                <div key={i} className="noncon-row"><span>{o.label}{o.count > 1 ? ` ×${o.count}` : ''}</span><span className="mono small">{Math.round(o.confidence * 100)}%</span></div>
              ))}
            </div>
          )}
          {dets.map((d, i) => (
            <div
              key={i}
              className={activeDet === i ? 'det active' : 'det'}
              onMouseEnter={() => { setShowBoxes(true); setActiveDet(i) }}
              onMouseLeave={() => setActiveDet(null)}
            >
              <div className="det-top"><CropThumb src={preview} bbox={d.bbox} alt={`Detected ${d.material} crop`} onOpen={() => setZoom({ src: preview, bbox: d.bbox, material: d.material, confidence: d.confidence, pct: d.share != null ? d.share : Math.round(d.confidence * 100) })} /><span className="mdot" style={{ background: MATERIAL_PAINT[d.material] || '#1f1f1f' }} /><span className="box-swatch" style={{ borderColor: boxColor(d.confidence) }} aria-hidden="true" /><b>{d.material}</b>
                <span className="conf" title={d.source || ''}>{d.share != null ? d.share : Math.round(d.confidence * 100)}%</span></div>
              <div className="frow">
                <label>Qty<input type="number" value={d.quantity} onChange={e => updateDet(i, 'quantity', e.target.value)} /></label>
                <label>Unit<input value={d.unit} onChange={e => updateDet(i, 'unit', e.target.value)} /></label>
              </div>
              <div className="frow">
                <label>Condition<select value={d.condition} onChange={e => setDetCondition(i, e.target.value)}>
                  {['Excellent', 'Good', 'Fair', 'Poor'].map(c => <option key={c}>{c}</option>)}
                </select></label>
                <label>Rate ₹ per {d.unit}<input type="number" min="0" step="1" inputMode="decimal" value={d.suggested_price_per_unit} onChange={e => updateDet(i, 'suggested_price_per_unit', e.target.value)} /></label>
              </div>
              <div className="rate-note">
                Salvage rate for used material, not the new-shop price.
                {' '}Buyers pay {d.quantity} {d.unit} × ₹{d.suggested_price_per_unit} = {fmtINR((Number(d.quantity) || 0) * (Number(d.suggested_price_per_unit) || 0))}.
                {materialMeta[d.material]?.market && (
                  <> Bengaluru new-material retail, Oct 2026: {materialMeta[d.material].market}.</>
                )}
              </div>
              <SizeBlock
                d={d}
                unit={dimUnit}
                onUnit={setDimUnit}
                onChange={(dims) => applyDims(i, dims)}
                onMeasure={() => setMeasuring({ index: i, material: d.material, mode: d.mode || 'area' })}
              />
              <div className="list-preview" aria-label="Listing preview">
                <span className="mono small">WILL BE LISTED AS</span>
                <b>Reclaimed {d.material} — {d.quantity} {d.unit}</b>
                {describeDims(d.mode || 'area', d.dims) && (
                  <span className="muted small">size {describeDims(d.mode || 'area', d.dims)}</span>
                )}
                <span className="muted small">{d.condition} condition · ₹{d.suggested_price_per_unit}/{d.unit} · Total {fmtINR((Number(d.quantity) || 0) * (Number(d.suggested_price_per_unit) || 0))}</span>
                {d.source && <span className="mono small muted">spotted by: {d.source}</span>}
              </div>
              <button className="cta ghost" onClick={() => confirm(d, i)} disabled={saving[i]}>{saving[i] ? 'Publishing…' : 'Confirm → Create listing'}<span className="cta-ic">+</span></button>
            </div>
          ))}
        </div>
      </div>
      {zoom && <CropViewer {...zoom} onClose={() => setZoom(null)} />}
      {measuring && preview && (
        <MeasureModal
          src={preview}
          material={measuring.material}
          mode={measuring.mode}
          calib={calib}
          onCalib={setCalib}
          initial={dets[measuring.index]?.dims}
          onApply={(part) => {
            const d = dets[measuring.index]
            applyDims(measuring.index, { ...(d?.dims || {}), ...part })
            setMeasuring(null)
          }}
          onClose={() => setMeasuring(null)}
        />
      )}
    </div>
  )
}

// ============================================================
// 2 · Marketplace + Map panel
// ============================================================
function MarketPanel({ auth, onRequireAuth, onUnauthorized, onGoUpload }) {
  // items is the list of listings from backend
  const [items, setItems] = useState([])
  // f has filters: search, material, condition, distance, location
  const [f, setF] = useState({ q: '', material: '', condition: '', max_distance_km: 100, lat: null, lng: null, address: '', source: '' })
  // mats is list of material names for dropdown
  const [mats, setMats] = useState([])
  // mapRef is the Cesium map div
  const mapRef = useRef(null)
  // mapObj is the Cesium viewer object
  const mapObj = useRef(null)
  // mapError shows if globe failed to load
  const [mapError, setMapError] = useState('')
  // loadingList keeps the grid from flashing "no listings" while it fetches
  const [loadingList, setLoadingList] = useState(true)
  const [loadError, setLoadError] = useState('')
  // filtersRef is the newest filters for a load() called from an event handler
  const filtersRef = useRef(f)
  filtersRef.current = f

  // load listings from backend with current filters.
  // `override` lets Reset search the new filters immediately, instead of
  // waiting for a state update to exist on the next render.
  const load = async (override) => {
    const f = override || filtersRef.current
    // build params by hand: URLSearchParams turns a null lat into "null"
    const p = new URLSearchParams()
    if (f.q) p.set('q', f.q)
    if (f.material) p.set('material', f.material)
    if (f.condition) p.set('condition', f.condition)
    if (f.max_distance_km) p.set('max_distance_km', f.max_distance_km)
    // no buyer point means no distance filter, not a fake one at Bengaluru centre
    if (f.lat != null && f.lng != null) { p.set('lat', f.lat); p.set('lng', f.lng) }
    setLoadingList(true)
    setLoadError('')
    try {
      const r = await fetch(`${API}/api/listings?` + p.toString())
      if (!r.ok) throw new Error(String(r.status))
      setItems(await r.json())
    } catch {
      // keep what is on screen: an empty grid would read as "nothing for sale"
      setLoadError('Could not reach the marketplace. Check the connection, then search again.')
    }
    setLoadingList(false)
  }

  // reset widens every filter and searches at once, keeping the buyer point
  const reset = () => {
    const next = { ...f, q: '', material: '', condition: '', max_distance_km: 100 }
    setF(next)
    load(next)
  }
  useEffect(() => { load() }, [f.lat, f.lng])
  // start the buyer point at this device, so distances mean something before
  // anyone types. A point the user picked already wins.
  useEffect(() => {
    let live = true
    readDeviceLocation()
      .then((p) => {
        if (live) setF(s => (s.lat == null && s.lng == null ? { ...s, lat: p.lat, lng: p.lng, source: 'device GPS' } : s))
      })
      .catch(() => {})
    return () => { live = false }
  }, [])
  useEffect(() => { fetch(`${API}/api/materials`).then(r => r.json()).then(j => setMats(j.map(m => m.name))).catch(() => {}) }, [])

  // init Cesium globe once, show pins, follow buyer location
  useEffect(() => {
    let alive = true
    ;(async () => {
      if (!window.Cesium) { setMapError('3D library failed to load. Filters still work.'); return }
      if (!mapRef.current) return
      const viewer = await createViewer(mapRef.current)
      if (!alive) { if (viewer && !viewer.isDestroyed()) viewer.destroy(); return }
      if (!viewer) { setMapError('Globe failed to start. Search and GPS still work.'); return }
      mapObj.current = viewer
      // open where the user is. With no permission, show the whole globe rather
      // than dropping them into a city they have never been to.
      const mine = await readDeviceLocation().catch(() => null)
      if (!alive) { if (viewer && !viewer.isDestroyed()) viewer.destroy(); return }
      if (mine) flyTo(viewer, mine.lat, mine.lng, 150000)
      else flyTo(viewer, WORLD_VIEW.lat, WORLD_VIEW.lng, WORLD_VIEW.height)
    })()
    return () => { alive = false; if (mapObj.current && !mapObj.current.isDestroyed()) { mapObj.current.destroy(); mapObj.current = null } }
  }, [])
  useEffect(() => { if (mapObj.current) setPins(mapObj.current, items) }, [items])
  useEffect(() => {
    if (mapObj.current && f.lat != null && f.lng != null) flyTo(mapObj.current, f.lat, f.lng, 60000)
  }, [f.lat, f.lng])

  // reqForm has buyer name, type, message
  const [reqForm, setReqForm] = useState({ buyer_name: auth?.user?.name || '', buyer_type: 'Architect', message: '' })
  useEffect(() => {
    if (auth?.user?.name) {
      setReqForm(s => (s.buyer_name ? s : { ...s, buyer_name: auth.user.name }))
    }
  }, [auth?.user?.name])
  const [notice, setNotice] = useState('')
  const [reqError, setReqError] = useState('')
  // reqBusy stops a second tap creating a duplicate request
  const [reqBusy, setReqBusy] = useState(false)
  // pendingDel holds the listing id waiting for a second tap. removing is two
  // steps on purpose: no window.confirm(), no alert(), same as the rest of the app.
  const [pendingDel, setPendingDel] = useState(null)
  const [delError, setDelError] = useState('')
  const [reportFor, setReportFor] = useState(null)
  const [marking, setMarking] = useState('')
  // zoom holds the listing photo that is open
  const [zoom, setZoom] = useState(null)
  const request = async (l) => {
    if (reqBusy) return
    if (!auth?.token) {
      onRequireAuth('Sign in or create an account to request materials.')
      return
    }
    setReqError('')
    setNotice('')
    setReqBusy(true)
    try {
      const r = await fetch(`${API}/api/requests`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${auth.token}` },
        body: JSON.stringify({
          listing_id: l.id,
          buyer_name: reqForm.buyer_name.trim() || auth.user.name,
          buyer_type: reqForm.buyer_type,
          message: reqForm.message,
          quantity: l.quantity,
        }),
      })
      if (r.status === 401) { onUnauthorized('Sign in to send a material request.'); return }
      if (!r.ok) {
        const err = await r.json().catch(() => ({}))
        setReqError(err.detail || 'Could not save that request. Please try again.')
        return
      }
      setNotice(`Requested: ${l.title}. Saved for the contractor.`)
    } catch {
      setReqError('Could not reach the server. That request was not saved.')
    } finally {
      setReqBusy(false)
    }
  }

  // Only the listing owner can remove their own listing.
  const remove = async (l) => {
    if (!auth?.token) {
      onRequireAuth('Sign in to remove your listing.')
      return
    }
    setDelError('')
    const r = await fetch(`${API}/api/listings/${l.id}`, {
      method: 'DELETE',
      headers: { Authorization: `Bearer ${auth.token}` },
    })
    if (r.status === 401) { onUnauthorized('Sign in to remove your listing.'); return }
    if (!r.ok) {
      const err = await r.json().catch(() => ({}))
      setDelError(err.detail || 'Could not remove that listing. Try again.')
      return
    }
    setPendingDel(null)
    setZoom(null)
    setNotice(`Removed: ${l.title}. Its photo goes too if nothing else uses it.`)
    load()
  }

  const markSold = async (l) => {
    if (!auth?.token) { onRequireAuth('Sign in to update your listing.'); return }
    setDelError('')
    setNotice('')
    setMarking(l.id)
    try {
      const r = await fetch(`${API}/api/listings/${l.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${auth.token}` },
        body: JSON.stringify({ status: 'sold' }),
      })
      if (r.status === 401) { onUnauthorized('Sign in to update your listing.'); return }
      if (!r.ok) {
        const err = await r.json().catch(() => ({}))
        setDelError(err.detail || 'Could not update that listing.')
        return
      }
      setNotice(`Marked sold: ${l.title}.`)
      load()
    } catch {
      setDelError('Could not reach the server. Listing was not updated.')
    } finally {
      setMarking('')
    }
  }

  return (
    <div>
      <div className="card bezel"><div className="card-in">
        <h2>Buyer location: set one to see distances, or leave it empty</h2>
        <LocationPicker compact lat={f.lat} lng={f.lng} address={f.address} source={f.source} onChange={(p) => setF(s => ({ ...s, ...p }))} />
        <div className="filters">
          <label>Search
            <input placeholder="teak, steel, doors…" value={f.q} inputMode="search" enterKeyHint="search"
              onChange={e => setF({ ...f, q: e.target.value })}
              onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); load() } }} />
          </label>
          <label>Material<select value={f.material} onChange={e => setF({ ...f, material: e.target.value })}>
            <option value="">All</option>{(mats.length ? mats : ['Wood', 'Bricks', 'Metal', 'Doors', 'Windows', 'Concrete']).map(m => <option key={m}>{m}</option>)}
          </select></label>
          <label>Condition<select value={f.condition} onChange={e => setF({ ...f, condition: e.target.value })}>
            <option value="">Any</option>{['Excellent', 'Good', 'Fair', 'Poor'].map(c => <option key={c}>{c}</option>)}
          </select></label>
          <label>Within km<input type="number" value={f.max_distance_km} onChange={e => setF({ ...f, max_distance_km: e.target.value })} /></label>
          <button className="cta sm" onClick={() => load()}>Search<span className="cta-ic">⌕</span></button>
          <button type="button" className="cta ghost sm" onClick={reset}>Reset</button>
        </div>
        {loadError && <div className="err empty-ill-wrap" role="alert"><img className="empty-ill" src={loadErrorArt} alt="" aria-hidden="true" />{loadError}</div>}
        <div className="mono small muted filter-count" role="status">
          {loadingList ? 'loading listings…' : `${items.length} listing${items.length === 1 ? '' : 's'} in range`}
        </div>
        <div className="frow">
          <label>Buyer name<input id="buyer-name" value={reqForm.buyer_name} placeholder="Your name" autoComplete="name" onChange={e => setReqForm({ ...reqForm, buyer_name: e.target.value })} /></label>
          <label>Type<select value={reqForm.buyer_type} onChange={e => setReqForm({ ...reqForm, buyer_type: e.target.value })}>
            {['Architect', 'Builder', 'Interior Designer', 'Artist', 'Contractor'].map(t => <option key={t}>{t}</option>)}
          </select></label>
        </div>
        {reqError && <div className="err" role="alert">{reqError}</div>}
        {delError && <div className="err" role="alert">{delError}</div>}
        {notice && <div className="ok-box" role="status">{notice}</div>}
      </div></div>

      <div className="grid2 market-grid">
        <div className="cards">
          {items.map(l => (
            <div key={l.id} className="card bezel"><div className="card-in">
              {(l.image_url || l.thumb_url) && (
                <div className="l-photo">
                  {/* feed loads the small copy; the viewer loads the full photo */}
                  <CropThumb
                    src={`${API}${l.thumb_url || l.image_url}`}
                    bbox={l.bbox}
                    alt={`${l.material} listing photo`}
                    onOpen={() => setZoom({
                      src: `${API}${l.image_url || l.thumb_url}`, bbox: l.bbox, material: l.material,
                      confidence: l.confidence, pct: l.confidence != null ? Math.round(l.confidence * 100) : null,
                    })}
                  />
                </div>
              )}
              <div className="l-top"><span className="mdot" style={{ background: MATERIAL_PAINT[l.material] || '#1f1f1f' }} /><b>{l.title}</b><span className="tag">{l.condition}</span></div>
              <div className="muted">{l.description}</div>
              <div className="l-meta mono">{l.quantity} {l.unit} · ₹{l.price_per_unit}/{l.unit} · total {fmtINR(l.quantity * l.price_per_unit)}{l.dimensions_label ? ` · ${l.dimensions_label}` : ''}{l.distance_km != null ? ` · ${l.distance_km} km` : ''}</div>
              <div className="muted small">
                {l.address || 'No location'}
                {l.contractor ? ` · ${l.contractor}` : ''}
                {l.confidence != null ? ` · AI ${Math.round(l.confidence * 100)}%` : ''}
              </div>
              <div className="l-acts">
                {auth?.user && l.owner_id === auth.user.id ? (
                  <>
                    <span className="tag own">Your listing</span>
                    <button type="button" className="cta ghost sm" onClick={() => markSold(l)} disabled={marking === l.id}>
                      {marking === l.id ? 'Updating…' : 'Mark sold'}
                    </button>
                    {pendingDel === l.id ? (
                      <>
                        <button className="cta sm" onClick={() => remove(l)}>Tap again to remove<span className="cta-ic">✕</span></button>
                        <button className="cta ghost sm" onClick={() => setPendingDel(null)}>Keep</button>
                      </>
                    ) : (
                      <button className="cta ghost sm" onClick={() => setPendingDel(l.id)} aria-label={`Remove ${l.title}`}>Remove<span className="cta-ic">✕</span></button>
                    )}
                  </>
                ) : (
                  <>
                    <button className="cta ghost sm" onClick={() => request(l)} disabled={reqBusy}>{reqBusy ? 'Sending…' : 'Request material'}<span className="cta-ic">→</span></button>
                    {auth?.user && (
                      <button type="button" className="cta ghost sm" onClick={() => setReportFor(l)}>Report</button>
                    )}
                  </>
                )}
              </div>
            </div></div>
          ))}
          {items.length === 0 && loadingList && <div className="skel"><i /><i /><i /></div>}
          {items.length === 0 && !loadingList && (
            <div className="empty empty-ill-wrap">
              <img className="empty-ill" src={searchArt} alt="" aria-hidden="true" />
              No listings match these filters.
              <div className="empty-act"><button type="button" className="cta sm" onClick={onGoUpload}>Publish from Upload</button></div>
            </div>
          )}
        </div>
        <div className="card bezel map-card"><div className="card-in">
          <h2>Nearby · 3D globe</h2>
          <div ref={mapRef} className="map" role="application" aria-label="3D globe of nearby listings" />
          {mapError && <div className="err" role="alert">{mapError}</div>}
          <div className="mono small">Satellite view · click a pin for details.</div>
        </div></div>
      </div>
      {zoom && <CropViewer {...zoom} onClose={() => setZoom(null)} />}
      {reportFor && auth?.token && (
        <ReportModal
          apiBase={API}
          token={auth.token}
          listing={reportFor}
          onClose={() => setReportFor(null)}
          onReported={() => {
            setNotice(`Reported: ${reportFor.title}. A moderator will review it.`)
            setReportFor(null)
          }}
        />
      )}
    </div>
  )
}

// ============================================================
// 3 · Smart Match panel
// ============================================================
function MatchPanel() {
  // q has what buyer is looking for: material, qty, location, condition, distance
  // no default point: matching without knowing where the buyer is would rank
  // everything around a city they never named
  const [q, setQ] = useState({ material: 'Wood', quantity: 500, lat: null, lng: null, condition: 'Good', max_distance_km: 50, address: '', source: '' })
  // res is the ranked match results
  const [res, setRes] = useState([])
  // mats is material names for dropdown
  const [mats, setMats] = useState([])
  const [matchError, setMatchError] = useState('')

  const run = async (override) => {
    const cur = override || q
    if (cur.lat == null || cur.lng == null) {
      setMatchError('Pick a buyer location first to score distances.')
      return
    }
    setMatchError('')
    const r = await fetch(`${API}/api/match`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      // Number(null) is 0, which would silently mean the Gulf of Guinea
      body: JSON.stringify({ ...cur, quantity: Number(cur.quantity), max_distance_km: Number(cur.max_distance_km) }),
    })
    if (!r.ok) {
      setMatchError('Could not run matching. Check inputs and try again.')
      return
    }
    const j = await r.json()
    setRes(j.results || [])
  }
  useEffect(() => {
    let live = true
    readDeviceLocation()
      .then((p) => {
        if (!live) return
        setQ(s => {
          if (s.lat != null && s.lng != null) return s
          const next = { ...s, lat: p.lat, lng: p.lng, source: 'device GPS' }
          run(next)
          return next
        })
      })
      .catch(() => {})
    return () => { live = false }
  }, [])
  useEffect(() => { fetch(`${API}/api/materials`).then(r => r.json()).then(j => setMats(j.map(m => m.name))).catch(() => {}) }, [])

  return (
    <div className="card bezel"><div className="card-in">
      <h2>Smart matching</h2>
      <p className="muted">Score = material 40% + quantity 25% + distance 20% + condition 15%.</p>
      <LocationPicker compact lat={q.lat} lng={q.lng} address={q.address} source={q.source} onChange={(p) => setQ(s => ({ ...s, ...p }))} />
      <div className="filters">
        <label>Material<select value={q.material} onChange={e => setQ({ ...q, material: e.target.value })}>
          {(mats.length ? mats : ['Wood', 'Bricks', 'Metal', 'Doors', 'Windows', 'Concrete']).map(m => <option key={m}>{m}</option>)}
        </select></label>
        <label>Qty needed<input type="number" value={q.quantity} onChange={e => setQ({ ...q, quantity: e.target.value })} /></label>
        <label>Condition<select value={q.condition} onChange={e => setQ({ ...q, condition: e.target.value })}>
          {['Excellent', 'Good', 'Fair', 'Poor'].map(c => <option key={c}>{c}</option>)}
        </select></label>
        <label>Within km<input type="number" value={q.max_distance_km} onChange={e => setQ({ ...q, max_distance_km: e.target.value })} /></label>
        <button className="cta sm" onClick={() => run()}>Find matches<span className="cta-ic">✦</span></button>
      </div>
      {matchError && <div className="err" role="alert">{matchError}</div>}
      <div className="match-list">
        {res.map(r => (
          <div key={r.id} className="match-row">
            <div className="score" style={{ '--s': r.match_score + '%' }}>{r.match_score}%</div>
            <div><span className="mdot" style={{ background: MATERIAL_PAINT[r.material] || '#1f1f1f' }} /><b>{r.title}</b><div className="muted small">{r.distance_km} km away · {r.condition} · {r.quantity} {r.unit} · {r.address}</div></div>
            <span className="tag">{r.material}</span>
          </div>
        ))}
        {res.length === 0 && (q.lat == null ? <div className="empty empty-ill-wrap"><img className="empty-ill" src={needLocationArt} alt="" aria-hidden="true" />Pick a buyer location to see matches.</div> : <div className="empty empty-ill-wrap"><img className="empty-ill" src={matchesArt} alt="" aria-hidden="true" />No matches in range.</div>)}
      </div>
    </div></div>
  )
}

// ============================================================
// 4 · Requests panel
// ============================================================
function RequestsPanel({ auth, onRequireAuth, onUnauthorized }) {
  const [rows, setRows] = useState([])
  const [view, setView] = useState('incoming')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [cancelId, setCancelId] = useState(null)
  const [busyId, setBusyId] = useState('')

  useEffect(() => {
    if (!auth?.token) {
      setRows([])
      setError('')
      return
    }
    let alive = true
    setLoading(true)
    setError('')
    fetch(`${API}/api/requests`, {
      headers: { Authorization: `Bearer ${auth.token}` },
    })
      .then(async r => {
        if (r.status === 401) { onUnauthorized('Sign in to view your requests.'); return null }
        if (!r.ok) throw new Error(String(r.status))
        return r.json()
      })
      .then(data => { if (alive && Array.isArray(data)) setRows(data) })
      .catch(() => { if (alive) setError('Could not load requests. Try again.') })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [auth?.token])

  const setStatus = async (id, status) => {
    if (!auth?.token) { onRequireAuth('Sign in to update request status.'); return }
    setError('')
    const r = await fetch(`${API}/api/requests/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${auth.token}` },
      body: JSON.stringify({ status }),
    })
    if (r.status === 401) { onUnauthorized('Sign in to update request status.'); return }
    if (!r.ok) {
      const err = await r.json().catch(() => ({}))
      setError(err.detail || 'Could not update request status.')
      return
    }
    const j = await r.json()
    setRows(prev => prev.map(x => x.id === id ? j : x))
  }

  const cancelRequest = async (r) => {
    if (!auth?.token) { onRequireAuth('Sign in to cancel a request.'); return }
    setError('')
    setNotice('')
    setBusyId(r.id)
    try {
      const res = await fetch(`${API}/api/requests/${r.id}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${auth.token}` },
      })
      if (res.status === 401) { onUnauthorized('Sign in to cancel a request.'); return }
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        setError(err.detail || 'Could not cancel that request.')
        return
      }
      setRows(prev => prev.filter(x => x.id !== r.id))
      setCancelId(null)
      setNotice(`Request cancelled: ${r.listing_title}.`)
    } catch {
      setError('Could not reach the server. That request was not cancelled.')
    } finally {
      setBusyId('')
    }
  }

  if (!auth?.token) {
    return (
      <div className="card bezel"><div className="card-in">
        <img className="auth-ill" src={signinArt} alt="" aria-hidden="true" />
        <h2>Requests</h2>
        <p className="muted">Sign in to manage incoming buyer inquiries on your listings or track requests you have sent.</p>
        <button type="button" className="cta sm" onClick={() => onRequireAuth('Sign in to view incoming and sent requests.')}>
          Sign In<span className="cta-ic">→</span>
        </button>
      </div></div>
    )
  }

  const incoming = rows.filter(r => r.direction === 'incoming')
  const outgoing = rows.filter(r => r.direction === 'outgoing')
  const shown = view === 'incoming' ? incoming : outgoing
  const statusTagClass = (s) => (s === 'accepted' ? 'tag ok' : s === 'declined' ? 'tag bad' : 'tag')

  return (
    <div className="card bezel"><div className="card-in">
      <div className="req-head">
        <h2>{view === 'incoming' ? 'Incoming requests' : 'My sent requests'}</h2>
        <div className="unit-toggle" role="tablist" aria-label="Request direction">
          <button
            type="button" role="tab" aria-selected={view === 'incoming'}
            className={view === 'incoming' ? 'on' : ''}
            onClick={() => setView('incoming')}
          >Incoming ({incoming.length})</button>
          <button
            type="button" role="tab" aria-selected={view === 'outgoing'}
            className={view === 'outgoing' ? 'on' : ''}
            onClick={() => setView('outgoing')}
          >My Sent ({outgoing.length})</button>
        </div>
      </div>
      <p className="muted">
        {view === 'incoming'
          ? 'Inquiries on listings you published. Accepting automatically updates listing inventory.'
          : 'Material requests you have sent to other contractors.'}
      </p>
      {error && <div className="err" role="alert">{error}</div>}
      {notice && <div className="ok-box" role="status">{notice}</div>}
      {loading && <div className="skel"><i /><i /></div>}
      {!loading && shown.length === 0 && (
        <div className="empty empty-ill-wrap">
          <img className="empty-ill" src={requestsArt} alt="" aria-hidden="true" />
          {view === 'incoming'
            ? 'No incoming requests yet for your listings.'
            : 'You have not sent any material requests yet.'}
        </div>
      )}
      <div className="match-list">
        {shown.map(r => (
          <div key={r.id} className="match-row">
            <span className={statusTagClass(r.status)}>{r.status}</span>
            <div>
              <b>{r.listing_title}</b>
              <div className="muted small">
                {view === 'incoming'
                  ? `${r.buyer_name} (${r.buyer_type}) · ${r.quantity} units · "${r.message || '—'}"`
                  : `Contractor: ${r.contractor || '—'} · ${r.quantity} units · "${r.message || '—'}"`}
              </div>
            </div>
            {view === 'incoming' && r.status === 'pending' ? (
              <span>
                <button type="button" className="cta sm" onClick={() => setStatus(r.id, 'accepted')}>Accept</button>
                {' '}
                <button type="button" className="cta sm ghost" onClick={() => setStatus(r.id, 'declined')}>Decline</button>
              </span>
            ) : view === 'outgoing' && r.status === 'pending' ? (
              <span className="req-actions">
                {cancelId === r.id ? (
                  <>
                    <button type="button" className="cta sm ghost" onClick={() => cancelRequest(r)} disabled={busyId === r.id}>
                      {busyId === r.id ? 'Cancelling…' : 'Confirm cancel'}
                    </button>
                    <button type="button" className="cta sm ghost" onClick={() => setCancelId(null)} disabled={busyId === r.id}>
                      Keep
                    </button>
                  </>
                ) : (
                  <button type="button" className="cta sm ghost" onClick={() => setCancelId(r.id)}>Cancel</button>
                )}
              </span>
            ) : <span className="mono small">{r.id}</span>}
          </div>
        ))}
      </div>
    </div></div>
  )
}



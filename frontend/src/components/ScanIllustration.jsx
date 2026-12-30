import { useEffect, useRef } from 'react'

// Loader art: a worker photographing a concrete pile, with the same scan beam
// the app runs over a real photo. Paused for reduced motion, like the old art.
export default function ScanIllustration({ className = '' }) {
  const ref = useRef(null)
  useEffect(() => {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      ref.current?.pauseAnimations()
    }
  }, [])

  return (
    <svg
      ref={ref}
      className={`scan-ill ${className}`.trim()}
      viewBox="6 14.75 294 106.25"
      role="img"
      aria-label="A worker photographing a pile of salvageable concrete"
    >
    <g>
    <g><path d="M22 36Q22 28 30 28Q33 20 41 21Q49 21 51 29Q59 29 59 36Z" fill="#FEF4E0"/></g>
    <g><path d="M196 28Q196 21 203 21Q206 14 214 15Q222 15 224 22Q232 22 232 28Z" fill="#FEF4E0"/></g>
    <g><path d="M8 120V96H26V120M32 120V86H50V120M56 120V102H72V120M264 120V94H282V120M288 120V104H300V120" fill="#FEF4E0" stroke="none"/></g>
    </g>
    <g><path d="M6 120H294" fill="none" stroke="#1F1E2A" strokeWidth="1.6"/></g>
    <g>
    <g>
    <g transform="translate(-167.47 -69) scale(1.9091) scale(0.446429) translate(0 -88)">
    <g transform="translate(-64 0) scale(1.6)">
    <rect x="210" y="184" width="23" height="9" rx="1" fill="#FFFFFF" stroke="#1F1E2A" strokeWidth="1.3"/>
    <rect x="214" y="175" width="19" height="9" rx="1" fill="#FEF4E0" stroke="#1F1E2A" strokeWidth="1.3"/>
    <path d="M221 185V192M224 176V183" fill="none" stroke="#1F1E2A"/>
    </g>
    </g>
    <g transform="translate(-30 -24) translate(-167.47 -69) scale(1.9091) scale(0.446429) translate(0 -88)">
    <g transform="translate(-64 0) scale(1.6)">
    <rect x="210" y="184" width="23" height="9" rx="1" fill="#FEF4E0" stroke="#1F1E2A" strokeWidth="1.3"/>
    <rect x="214" y="175" width="19" height="9" rx="1" fill="#FFFFFF" stroke="#1F1E2A" strokeWidth="1.3"/>
    <path d="M221 185V192M224 176V183" fill="none" stroke="#1F1E2A"/>
    </g>
    </g>
    <g transform="translate(24 -24) translate(-167.47 -69) scale(1.9091) scale(0.446429) translate(0 -88)">
    <g transform="translate(-64 0) scale(1.6)">
    <rect x="210" y="184" width="23" height="9" rx="1" fill="#FFFFFF" stroke="#1F1E2A" strokeWidth="1.3"/>
    <rect x="214" y="175" width="19" height="9" rx="1" fill="#FEECC9" stroke="#1F1E2A" strokeWidth="1.3"/>
    <path d="M221 185V192M224 176V183" fill="none" stroke="#1F1E2A"/>
    </g>
    </g>
    <g>
    <animateTransform attributeName="transform" type="translate" values="0 0;0 -21;0 0" dur="1.8s" repeatCount="indefinite"/>
    <rect x="46" y="94" width="66" height="6" rx="2" fill="#FBB833"/><path d="M78.50 96.50 L78.69 96.68 L78.98 96.96 L79.49 96.89 L78.55 96.71 Z" fill="#FBB833"/>
    </g>
    <g stroke="#FBB833" strokeWidth="1.8" fill="none" strokeLinecap="round">
    <path d="M46 102V94H54"/>
    <path d="M104 102V94H96"/>
    <path d="M46 112V120H54"/>
    <path d="M104 112V120H96"/>
    </g>
    </g>
    <g transform="translate(235 120) scale(-0.6880 0.6880) translate(0 -196)">
    <path d="M0.00 163.90L-0.33 177.30L-3.20 190.59" fill="none" stroke="#1F1E2A" strokeWidth="4.8" strokeLinecap="round" strokeLinejoin="round"/>
    <path d="M-3.92 192.56L0.03 194.00" fill="none" stroke="#1F1E2A" strokeWidth="3.6" strokeLinecap="round" strokeLinejoin="round"/>
    <path d="M0.00 163.90L2.80 177.00L3.40 190.59" fill="none" stroke="#1F1E2A" strokeWidth="4.8" strokeLinecap="round" strokeLinejoin="round"/>
    <path d="M2.68 192.56L6.63 194.00" fill="none" stroke="#1F1E2A" strokeWidth="3.6" strokeLinecap="round" strokeLinejoin="round"/>
    <path d="M-2.32 149.07L1.07 158.27L-0.60 166.60" fill="none" stroke="#1F1E2A" strokeWidth="3.8" strokeLinecap="round" strokeLinejoin="round"/>
    <circle cx="-0.60" cy="166.60" r="1.9" fill="#1F1E2A"/>
    <g transform="translate(0.00 163.90) rotate(-2)">
    <ellipse cx="-4.90" cy="-18.90" rx="3.4" ry="4.0" transform="rotate(-22 -4.90 -18.90)" fill="#1F1E2A"/>
    <rect x="-6.45" y="-20.50" width="12.90" height="24.40" rx="5.07" fill="#1F1E2A"/>
    <circle cx="0.60" cy="-25.75" r="4.5" fill="#1F1E2A"/>
    <path d="M4.35 -1.30 C4.75 -2.80 4.65 -4.10 3.95 -4.95 C4.75 -5.35 5.05 -6.20 4.80 -7.00 C4.10 -6.20 3.10 -5.95 1.90 -6.05 C0.40 -6.35 -2.10 -6.30 -3.50 -5.45 C-5.05 -4.55 -5.60 -2.70 -5.40 -0.80 C-5.25 0.60 -4.75 1.55 -4.00 2.10 C-3.80 2.20 -3.70 2.05 -3.75 1.90 Z" transform="translate(0.60 -25.75) scale(1.000)" fill="#1F1E2A"/>
    </g>
    <path d="M0.17 148.78L5.91 140.84L8.00 132.60" fill="none" stroke="#1F1E2A" strokeWidth="3.8" strokeLinecap="round" strokeLinejoin="round"/>
    <circle cx="8.00" cy="132.60" r="1.9" fill="#1F1E2A"/>
    </g>
    <g transform="rotate(-14 227 76)">
    <rect x="219" y="68" width="12" height="17" rx="2" fill="#1F1E2A"/>
    <rect x="221" y="71" width="8" height="11" rx="1" fill="#FFFFFF"/>
    <path d="M223 78V74H227" fill="none" stroke="#FBB833" strokeWidth="1.4" strokeLinecap="round"/>
    </g>
    </g>
    </svg>
  )
}

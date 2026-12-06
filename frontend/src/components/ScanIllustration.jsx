// ScanIllustration is the loader: a flat vector scene in the same amber as the
// rest of the site. Drawn here rather than pulled from unDraw so it carries our
// palette, stays a few KB of inline SVG, and needs no attribution or CDN.
//
// Geometry is deliberately simple: flat shapes, no outlines, one accent colour,
// like the unDraw library the idea comes from. The pile is what the app does —
// photo in, materials boxed and measured out.
const AMBER = '#fbb833'
const AMBER_DEEP = '#f0a92a'
const CONCRETE = '#c6c6c6'
const CONCRETE_D = '#b2b2b2'

export default function ScanIllustration({ className = '' }) {
  return (
    <svg className={`scan-ill ${className}`.trim()} viewBox="0 0 320 200" role="img"
      aria-label="A worker photographing a pile of bricks">
      {/* ground shadow */}
      <ellipse cx="160" cy="186" rx="128" ry="9" fill={CONCRETE} opacity=".55" />

      {/* brick pile, three staggered courses */}
      <g>
        <rect x="34" y="150" width="40" height="26" rx="2" fill={CONCRETE_D} />
        <rect x="78" y="150" width="40" height="26" rx="2" fill={CONCRETE} />
        <rect x="122" y="150" width="30" height="26" rx="2" fill={CONCRETE_D} />
        <rect x="44" y="122" width="40" height="26" rx="2" fill={CONCRETE} />
        <rect x="88" y="122" width="40" height="26" rx="2" fill={CONCRETE_D} />
        <rect x="52" y="94" width="36" height="26" rx="2" fill={CONCRETE_D} />
        <rect x="92" y="94" width="36" height="26" rx="2" fill={CONCRETE} />
      </g>

      {/* the boxed object: what the detector draws around one brick */}
      <rect x="44" y="122" width="40" height="26" rx="2" fill={AMBER} opacity=".22" />
      <g stroke={AMBER} strokeWidth="2.5" fill="none" strokeLinecap="round">
        <path d="M44 130 v-8 h8" />
        <path d="M84 130 v-8 h-8" />
        <path d="M44 140 v8 h8" />
        <path d="M84 140 v8 h-8" />
      </g>
      {/* sweep that says "reading the photo" */}
      <rect className="scan-beam" x="44" y="122" width="40" height="7" rx="2" fill={AMBER} opacity=".5" />

      {/* measured width, tied to the pile edges by two short leaders */}
      <g className="dim" stroke={AMBER} strokeWidth="2" strokeLinecap="round">
        <line className="dim-line" x1="52" y1="84" x2="128" y2="84" strokeDasharray="5 5" />
        <line x1="52" y1="84" x2="52" y2="94" />
        <line x1="128" y1="84" x2="128" y2="94" />
      </g>

      {/* worker, phone up */}
      <g>
        <path d="M234 150 l-6 30" stroke="#2b2b2b" strokeWidth="11" strokeLinecap="round" fill="none" />
        <path d="M243 150 l7 30" stroke="#2b2b2b" strokeWidth="11" strokeLinecap="round" fill="none" />
        <rect x="214" y="96" width="40" height="62" rx="17" fill="#1f1f1f" />
        <rect x="214" y="118" width="40" height="8" fill={AMBER} />
        {/* arm down at the side */}
        <path d="M220 104 l-4 26" stroke="#1f1f1f" strokeWidth="9" strokeLinecap="round" fill="none" />
        {/* arm up, hand on the phone */}
        <path d="M248 104 l14 -18" stroke="#1f1f1f" strokeWidth="9" strokeLinecap="round" fill="none" />
        <circle cx="234" cy="78" r="15" fill="#e9b48c" />
        <path d="M218 76 a16 16 0 0 1 32 0 Z" fill={AMBER} />
        <rect x="212" y="73" width="44" height="5" rx="2.5" fill={AMBER_DEEP} />
        {/* phone, tilted towards the pile */}
        <g transform="rotate(-18 268 82)">
          <rect x="254" y="71" width="28" height="20" rx="3" fill="#2b2b2b" />
          <rect x="257" y="74" width="22" height="14" rx="1.5" fill="#e6e6e6" />
          <rect className="phone-box" x="260" y="78" width="12" height="7" rx="1" fill={AMBER} />
        </g>
      </g>
    </svg>
  )
}

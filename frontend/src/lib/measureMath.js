// Dimension maths for the photo ruler.
// Millimetres are the only internal unit. Feet and metres are display choices.

export const MM_PER_FT = 304.8
const MM_PER_IN = 25.4
const SQFT_MM2 = MM_PER_FT * MM_PER_FT
const CUFT_MM3 = MM_PER_FT ** 3

// A known object in the photo sets the scale — the same idea as the reference
// sheet in the iPhone Measure app, except the reference is already on site.
export const REFERENCES = [
  { id: 'brick-190', label: 'Brick, long edge — 190 mm', mm: 190 },
  { id: 'brick-90', label: 'Brick, short edge — 90 mm', mm: 90 },
  { id: 'tile-600', label: 'Tile or paver — 600 mm', mm: 600 },
  { id: 'ply-2440', label: 'Plywood sheet, 8 ft — 2440 mm', mm: 2440 },
  { id: 'door-2130', label: 'Door height, 7 ft — 2130 mm', mm: 2130 },
  { id: 'window-1220', label: 'Window width, 4 ft — 1220 mm', mm: 1220 },
]

// A rectangle of known size lying on the surface you are measuring. Four
// corners of one of these define the surface, so the camera angle stops
// mattering. Keep these things people actually have on site.
export const RECTANGLES = [
  { id: 'a4', label: 'A4 sheet — 297 × 210 mm', w: 297, h: 210 },
  { id: 'a5', label: 'A5 sheet — 210 × 148 mm', w: 210, h: 148 },
  { id: 'brick', label: 'Brick face — 190 × 90 mm', w: 190, h: 90 },
  { id: 'tile', label: 'Tile or paver — 600 × 600 mm', w: 600, h: 600 },
  { id: 'paver', label: 'Paver — 200 × 100 mm', w: 200, h: 100 },
  { id: 'ply', label: 'Plywood sheet — 2440 × 1220 mm', w: 2440, h: 1220 },
]

const round1 = (n) => Math.round(n * 10) / 10

export const toMm = (value, unit) => {
  const n = Number(value)
  if (!Number.isFinite(n) || n <= 0) return 0
  return Math.round(unit === 'm' ? n * 1000 : n * MM_PER_FT)
}

export const fromMm = (mm, unit) => {
  const n = Number(mm)
  if (!Number.isFinite(n) || n <= 0) return ''
  const v = unit === 'm' ? n / 1000 : n / MM_PER_FT
  return String(round1(v))
}

// ---- perspective scale ----------------------------------------------------
// A lens square to the face makes one millimetre the same number of pixels
// everywhere, so a straight image distance is the real distance. Tilt the
// phone and the far edge compresses: a 30 cm slab shot from standing height
// reads as metres. Four corners of a known rectangle make the surface itself
// the scale — the rectangle maps to its true size, and every other point on
// that plane comes back in millimetres whatever the camera did. Same idea as
// Criminisi's single-view metrology and the "perspective reference" in
// ImageMeter; the old 2-tap scale is the special case where the tilt is zero.

// Solve 8 equations by Gauss-Jordan. The 9th element of a homography is 1.
function solve8(A, b) {
  const n = 8
  const M = A.map((row, i) => [...row, b[i]])
  for (let col = 0; col < n; col++) {
    let piv = col
    for (let r = col + 1; r < n; r++) if (Math.abs(M[r][col]) > Math.abs(M[piv][col])) piv = r
    // All four corners on one line: no plane to measure on.
    if (Math.abs(M[piv][col]) < 1e-12) return null
    if (piv !== col) { const t = M[piv]; M[piv] = M[col]; M[col] = t }
    const d = M[col][col]
    for (let c = col; c <= n; c++) M[col][c] /= d
    for (let r = 0; r < n; r++) {
      if (r === col) continue
      const f = M[r][col]
      if (!f) continue
      for (let c = col; c <= n; c++) M[r][c] -= f * M[col][c]
    }
  }
  return M.map((row) => row[n])
}

// DLT from four image points to four points in millimetres.
export function homography(src, dst) {
  if (!src || !dst || src.length < 4 || dst.length < 4) return null
  const A = []
  const b = []
  for (let i = 0; i < 4; i++) {
    const { x, y } = src[i]
    const { x: X, y: Y } = dst[i]
    A.push([x, y, 1, 0, 0, 0, -X * x, -X * y]); b.push(X)
    A.push([0, 0, 0, x, y, 1, -Y * x, -Y * y]); b.push(Y)
  }
  const h = solve8(A, b)
  if (!h || h.some((v) => !Number.isFinite(v))) return null
  return [[h[0], h[1], h[2]], [h[3], h[4], h[5]], [h[6], h[7], 1]]
}

// The homography that turns a rectangle's four corners into a metre grid.
export function rectHomography(corners, wMm, hMm) {
  if (!corners || corners.length < 4 || !(wMm > 0) || !(hMm > 0)) return null
  return homography(corners, [
    { x: 0, y: 0 }, { x: wMm, y: 0 }, { x: wMm, y: hMm }, { x: 0, y: hMm },
  ])
}

// Image point (fraction of width/height) to plane point in millimetres.
export function project(H, p) {
  if (!H || !p) return null
  const w = H[2][0] * p.x + H[2][1] * p.y + H[2][2]
  if (Math.abs(w) < 1e-12) return null
  return {
    x: (H[0][0] * p.x + H[0][1] * p.y + H[0][2]) / w,
    y: (H[1][0] * p.x + H[1][1] * p.y + H[1][2]) / w,
  }
}

export function planeMm(H, a, b) {
  const A = project(H, a)
  const B = project(H, b)
  return A && B ? Math.hypot(B.x - A.x, B.y - A.y) : 0
}

// Width across a run, taken on the reference plane, so neither a slanted
// finger nor a tilted camera inflates it.
export function planePerpendicularMm(H, length, width) {
  const a = project(H, length.a)
  const b = project(H, length.b)
  const c = project(H, width.a)
  const d = project(H, width.b)
  if (!a || !b || !c || !d) return 0
  const lx = b.x - a.x, ly = b.y - a.y
  const wx = d.x - c.x, wy = d.y - c.y
  const ll = Math.hypot(lx, ly)
  return ll ? Math.abs(lx * wy - ly * wx) / ll : Math.hypot(wx, wy)
}

// Four corners in the order the user tapped them: a bow-tie or a sliver is a
// mis-tap, not a surface, and a homography from it is nonsense.
export function quadOk(pts) {
  if (!pts || pts.length < 4) return false
  const [a, b, c, d] = pts
  const side = (p, q, r) => (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x)
  const crosses = (p, q, r, s) => side(p, q, r) * side(p, q, s) < 0 && side(r, s, p) * side(r, s, q) < 0
  if (crosses(a, b, c, d) || crosses(b, c, d, a)) return false
  const area = Math.abs(a.x * b.y - b.x * a.y + b.x * c.y - c.x * b.y + c.x * d.y - d.x * c.y + d.x * a.y - a.x * d.y) / 2
  return area > 0.004
}

export const sqFt = (l, w) => (l > 0 && w > 0 ? (l * w) / SQFT_MM2 : 0)
export const cuFt = (l, w, h) => (l > 0 && w > 0 && h > 0 ? (l * w * h) / CUFT_MM3 : 0)

// The width of a run is the distance across it, at right angles to its length.
// A finger drawn across a slanted pile is longer than the pile is wide, so the
// width is the component of the width line that is perpendicular to the length
// line. Inputs are { a: {x,y}, b: {x,y} } in the same pixel space.
export function perpendicularPx(length, width) {
  const wx = width.b.x - width.a.x
  const wy = width.b.y - width.a.y
  const lx = length.b.x - length.a.x
  const ly = length.b.y - length.a.y
  const ll = Math.hypot(lx, ly)
  if (ll === 0) return Math.hypot(wx, wy)
  return Math.abs(lx * wy - ly * wx) / ll
}

// The quantity a listing stores, in the material's own unit.
export function measuredQuantity(mode, dims) {
  if (!dims) return null
  if (mode === 'area') {
    const v = sqFt(dims.length_mm, dims.width_mm)
    return v > 0 ? round1(v) : null
  }
  if (mode === 'volume') {
    const v = cuFt(dims.length_mm, dims.width_mm, dims.height_mm)
    return v > 0 ? round1(v) : null
  }
  if (mode === 'length') return dims.length_mm > 0 ? round1(dims.length_mm / 1000) : null
  if (mode === 'weight') return dims.kg > 0 ? round1(dims.kg) : null
  if (mode === 'pieces') return dims.pieces > 0 ? Math.round(dims.pieces) : null
  return null
}

// 7′ 2″ — the way a site talks about a plank.
export function fmtFeet(mm) {
  const n = Number(mm)
  if (!Number.isFinite(n) || n <= 0) return '—'
  const totalIn = n / MM_PER_IN
  const ft = Math.floor(totalIn / 12)
  const inch = Math.round(totalIn - ft * 12)
  if (inch === 12) return `${ft + 1}′`
  return ft ? `${ft}′ ${inch}″` : `${inch}″`
}

export const fmtMetres = (mm) => {
  const n = Number(mm)
  return Number.isFinite(n) && n > 0 ? `${(n / 1000).toFixed(2)} m` : '—'
}

// One short line for the listing card and the preview.
export function describeDims(mode, dims) {
  if (!dims) return ''
  if (mode === 'weight') return dims.kg > 0 ? `${round1(dims.kg)} kg` : ''
  if (mode === 'pieces') return dims.pieces > 0 ? `${Math.round(dims.pieces)} pcs` : ''
  // a pipe is one run: its length, not a length × width
  if (mode === 'length') return dims.length_mm > 0 ? fmtMetres(dims.length_mm) : ''
  const bits = [dims.length_mm, dims.width_mm]
  if (mode === 'volume') bits.push(dims.height_mm)
  if (!bits.every((v) => v > 0)) return ''
  return bits.map(fmtFeet).join(' × ')
}

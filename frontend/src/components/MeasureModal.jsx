import { useEffect, useMemo, useRef, useState } from 'react'
import {
  RECTANGLES, REFERENCES, fmtFeet, fmtMetres, perpendicularPx, planeMm,
  planePerpendicularMm, quadOk, rectHomography,
} from '../lib/measureMath.js'

// MeasureModal is a photo ruler with two ways to set the scale.
//
// Flat (2 taps): a known length in the photo, measured across the image. Sound
// only while the lens is square to the face, because a tilted camera compresses
// the far side. That is how a 30 cm slab came out as metres.
//
// Corners (4 taps): four corners of a known rectangle lying on the surface.
// Those four points define the surface, so a length comes back in millimetres
// whatever the camera angle. This is the mode to use, and the default.
//
// Points are stored as fractions of the image, so a resize never moves them.
const HIT = 0.035 // how near (as a fraction of the image) counts as grabbing an end
// A scale line this small on the photo is almost always a tiny distant object
// or a slip of the finger, and it is what turned a 30 cm slab into "5 m". The
// threshold sits above HIT on purpose: taps closer than HIT drag the first
// point instead of making a line, so anything below that can never be a scale.
const MIN_CALIB_FRAC = 0.06 // of the image diagonal
const CORNER_NAMES = ['top-left', 'top-right', 'bottom-right', 'bottom-left']

// Reorder 4 corners into the correct order for homography computation.
// The homography expects corners in clockwise order: top-left, top-right, bottom-right, bottom-left.
// Given any 4 points, we sort them by their position around the centroid.
function reorderCorners(pts) {
  if (!pts || pts.length !== 4) return pts
  // Compute centroid
  const cx = pts.reduce((sum, p) => sum + p.x, 0) / 4
  const cy = pts.reduce((sum, p) => sum + p.y, 0) / 4
  // Determine position of each point relative to centroid
  // and sort to get clockwise order starting from top-left
  const points = [...pts]
  const getQuadrant = (p) => {
    if (p.x < cx && p.y < cy) return 0 // top-left
    if (p.x >= cx && p.y < cy) return 1 // top-right
    if (p.x >= cx && p.y >= cy) return 2 // bottom-right
    return 3 // bottom-left
  }
  const quadrantMap = points.map(p => getQuadrant(p))
  // Sort by quadrant first, then by distance from centroid within quadrant
  const indexed = points.map((p, i) => ({ p, q: quadrantMap[i], o: i }))
  indexed.sort((a, b) => {
    if (a.q !== b.q) return a.q - b.q
    const da = Math.hypot(a.p.x - cx, a.p.y - cy)
    const db = Math.hypot(b.p.x - cx, b.p.y - cy)
    return da - db
  })
  return indexed.map(({ p }) => p)
}

// New: reorder 4 circle points into clockwise order for homography computation.
// Given any 4 points on a circle, sort them clockwise starting from top-left.
function reorderCirclePoints(pts) {
  if (!pts || pts.length !== 4) return pts
  // Compute centroid
  const cx = pts.reduce((sum, p) => sum + p.x, 0) / 4
  const cy = pts.reduce((sum, p) => sum + p.y, 0) / 4
  // Compute angle from centroid for each point
  const getAngle = (p) => Math.atan2(p.y - cy, p.x - cx)
  // Sort by angle to get clockwise order starting from top-left (angle -PI/2)
  const indexed = pts.map((p, i) => ({ p, a: getAngle(p), i }))
  indexed.sort((a, b) => {
    // Normalize angles to be relative to centroid for proper sorting
    const norm = (a) => {
      let ang = a.a
      if (ang < -Math.PI) ang += 2 * Math.PI
      if (ang >= Math.PI) ang -= 2 * Math.PI
      return ang
    }
    const na = norm(a)
    const nb = norm(b)
    // Sort clockwise: angles from PI/2 through 5PI/2 (starting from top-left)
    // We want top-left first (angle around -PI/2 or 3PI/2), then top-right, bottom-right, bottom-left
    const startAngle = Math.atan2(-1, 0) // -PI/2 = top-left direction
    const offsetA = (norm(a) - startAngle + 2 * Math.PI) % (2 * Math.PI)
    const offsetB = (norm(b) - startAngle + 2 * Math.PI) % (2 * Math.PI)
    return offsetA - offsetB
  })
  return indexed.map(({ p }) => p)
}

export default function MeasureModal({ src, material, mode, calib, onCalib, initial, onApply, onClose }) {
  const imgRef = useRef(null)
  const [step, setStep] = useState(calib ? 'length' : 'calibrate')
  // 'plane' is the default: four corners beat two taps on a real site photo.
  const [method, setMethod] = useState(calib?.method === 'flat' ? 'flat' : 'plane')
  // flat calibration: { mmPerPx, refMm, frameMm }
  const [ref, setRef] = useState(calib?.method === 'flat' ? calib : null)
  // plane calibration: the four image corners of the known rectangle
  const [corners, setCorners] = useState(calib?.method === 'plane' ? (calib.corners || []) : [])
  const [rectId, setRectId] = useState(calib?.method === 'plane' ? (calib.refId || 'a4') : 'a4')
  const [customW, setCustomW] = useState('')
  const [customH, setCustomH] = useState('')
  // circle calibration: { circlePx, circleMm }
  const [circleRef, setCircleRef] = useState(calib?.method === 'circle' ? calib : null)
  // circle measurement: tapped points on/around the circle
  const [circlePoints, setCirclePoints] = useState([])
  // circle calibration inputs
  const [circleDiameter, setCircleDiameter] = useState('')
  // flat calibration inputs
  const [refId, setRefId] = useState('')
  const [customLength, setCustomLength] = useState('')
  const [customUnit, setCustomUnit] = useState('mm')
  const [pending, setPending] = useState([])
  const [length, setLength] = useState(initial?.length_mm ? initial.length_mm : null)
  const [width, setWidth] = useState(initial?.width_mm ? initial.width_mm : null)
  const [lengthLine, setLengthLine] = useState(null)
  const [widthLine, setWidthLine] = useState(null)
  // drag names the end under the finger: 'length-a', 'length-b', 'width-a',
  // 'corner-2' or 'pending'
  const [drag, setDrag] = useState(null)
  // cursor follows the pointer so a half-drawn line shows a running measurement
  const [cursor, setCursor] = useState(null)
  const [calibErr, setCalibErr] = useState('')

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  // The rectangle in millimetres. Its own size is the scale, so this is the one
  // number the user has to know for certain.
  const rect = useMemo(() => {
    if (rectId === 'custom') {
      const w = Number(customW)
      const h = Number(customH)
      return { id: 'custom', label: 'your rectangle', w: w > 0 ? w : 0, h: h > 0 ? h : 0 }
    }
    return RECTANGLES.find(r => r.id === rectId) || RECTANGLES[0]
  }, [rectId, customW, customH])

  // The homography is the whole point: image fractions -> millimetres on the
  // surface. Null while the corners are incomplete or crossed over.
  const planeH = useMemo(() => {
    if (method !== 'plane' || corners.length < 4 || !(rect.w > 0) || !(rect.h > 0)) return null
    return quadOk(corners) ? rectHomography(corners, rect.w, rect.h) : null
  }, [method, corners, rect.w, rect.h])

  // A custom reference is typed in whatever the tape said. Millimetres are the
  // only unit the maths uses, so convert here instead of trusting the number.
  const UNIT_MM = { mm: 1, cm: 10, in: 25.4 }
  const customMm = Number(customLength) * (UNIT_MM[customUnit] || 1)
  const flatRefMm = refId === 'custom'
    ? (Number.isFinite(customMm) && customMm > 0 ? customMm : 0)
    : (REFERENCES.find(r => r.id === refId)?.mm || 0)
  const flatRefLabel = REFERENCES.find(r => r.id === refId)?.label || 'reference'
  const mmPerPx = ref?.mmPerPx || 0
  // Flat mode is ready once a length is chosen (and stays ready after it has
  // been calibrated); plane mode once the four corners form a real surface.
  const scaleReady = method === 'plane'
    ? Boolean(planeH)
    : method === 'circle'
      ? Boolean(circleRef && circleRef.circleMm > 0 && circlePoints.length >= 4)
      : Boolean(flatRefMm > 0 || mmPerPx > 0)

  // Pixel distance in the original photo, not on screen, so the scale holds at
  // any zoom or window size.
  const measureOf = (a, b) => {
    const img = imgRef.current
    if (!img || img.naturalWidth === 0 || !a || !b) return 0
    const dx = (b.x - a.x) * img.naturalWidth
    const dy = (b.y - a.y) * img.naturalHeight
    return Math.hypot(dx, dy)
  }
  const mmOf = (line) => {
    if (!line) return 0
    if (method === 'plane') return planeH ? Math.round(planeMm(planeH, line.a, line.b)) : 0
    if (method === 'circle') return circleH ? Math.round(planeMm(circleH, line.a, line.b)) : 0
    return mmPerPx > 0 ? Math.round(measureOf(line.a, line.b) * mmPerPx) : 0
  }
  // Width is measured across the length, not along the drag, so a slanted line
  // does not overstate the pile. On the plane this is done in millimetres; on a
  // flat photo it is the same perpendicular in pixel space.
  const widthMmOf = (lenLine, widLine) => {
    if (!widLine) return 0
    if (method === 'plane') {
      if (!planeH || !lenLine) return planeH ? Math.round(planeMm(planeH, widLine.a, widLine.b)) : 0
      return Math.round(planePerpendicularMm(planeH, lenLine, widLine))
    }
    if (method === 'circle') {
      if (!circleH || !lenLine) return circleH ? Math.round(planeMm(circleH, widLine.a, widLine.b)) : 0
      return Math.round(planePerpendicularMm(circleH, lenLine, widLine))
    }
    const img = imgRef.current
    if (!img || img.naturalWidth === 0 || mmPerPx <= 0) return 0
    const sx = img.naturalWidth
    const sy = img.naturalHeight
    const scaled = (l) => ({ a: { x: l.a.x * sx, y: l.a.y * sy }, b: { x: l.b.x * sx, y: l.b.y * sy } })
    const px = lenLine ? perpendicularPx(scaled(lenLine), scaled(widLine)) : measureOf(widLine.a, widLine.b)
    return Math.round(px * mmPerPx)
  }

  const pointAt = (e) => {
    const img = imgRef.current
    if (!img) return null
    const r = img.getBoundingClientRect()
    if (!r.width || !r.height) return null
    return {
      x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)),
      y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)),
    }
  }

  // Ends already on the photo, so a touch near one grabs it instead of starting
  // a new line. This is the whole "drag the dot" interaction, and it is how a
  // mis-tapped corner is fixed without starting over.
  const nearestEnd = (p) => {
    const ends = []
    if (lengthLine) ends.push({ id: 'length-a', p: lengthLine.a }, { id: 'length-b', p: lengthLine.b })
    if (widthLine) ends.push({ id: 'width-a', p: widthLine.a }, { id: 'width-b', p: widthLine.b })
    if (method === 'plane') corners.forEach((c, i) => ends.push({ id: `corner-${i}`, p: c }))
    if (method === 'circle') circlePoints.forEach((c, i) => ends.push({ id: `circle-${i}`, p: c }))
    if (pending.length === 1) ends.push({ id: 'pending', p: pending[0] })
    let hit = null
    let best = HIT
    for (const end of ends) {
      const d = Math.hypot(end.p.x - p.x, end.p.y - p.y)
      if (d <= best) { hit = end.id; best = d }
    }
    return hit
  }

  // A new set of corners changes every number on the photo, so the lines are
  // re-measured rather than left stale. Invalid corners only raise the error.
  const commitPlane = (next) => {
    if (!(rect.w > 0 && rect.h > 0)) {
      setCalibErr('Type the rectangle width and height first.')
      return false
    }
    if (!quadOk(next)) {
      setCalibErr('Those corners cross over or cover too little of the photo. Drag one to fix it, or retake.')
      return false
    }
    const H = rectHomography(next, rect.w, rect.h)
    if (!H) {
      setCalibErr('Could not read a surface from those corners — drag them to the rectangle’s real corners.')
      return false
    }
    setCalibErr('')
    onCalib({ method: 'plane', H, corners: next, refW: rect.w, refH: rect.h, refId: rect.id, refLabel: rect.label })
    if (lengthLine) setLength(Math.round(planeMm(H, lengthLine.a, lengthLine.b)))
    if (lengthLine && widthLine) setWidth(Math.round(planePerpendicularMm(H, lengthLine, widthLine)))
    return true
  }

  const moveTo = (id, p) => {
    if (id === 'pending') { setPending([p]); return }
    if (id.startsWith('corner-')) {
      const i = Number(id.slice(7))
      const next = corners.map((c, j) => (j === i ? p : c))
      setCorners(next)
      if (next.length === 4) commitPlane(next)
      return
    }
    if (id === 'length-a' || id === 'length-b') {
      const next = { ...lengthLine, [id === 'length-a' ? 'a' : 'b']: p }
      setLengthLine(next)
      setLength(mmOf(next))
      if (widthLine) setWidth(widthMmOf(next, widthLine))
      return
    }
    const next = { ...widthLine, [id === 'width-a' ? 'a' : 'b']: p }
    setWidthLine(next)
    setWidth(widthMmOf(lengthLine, next))
  }

  // Second tap: the scale is set, or the line is committed.
  const tapAt = (p) => {
    if (step === 'calibrate' && method === 'plane') {
      if (!(rect.w > 0 && rect.h > 0)) {
        setCalibErr('Type the rectangle width and height first.')
        return
      }
      if (corners.length >= 4) {
        setCalibErr('Four corners are placed. Drag one to fix it, or tap Retake corners.')
        return
      }
      const next = [...corners, p]
      setCorners(next)
      if (next.length === 4) {
        // Reorder corners for homography computation
        const ordered = reorderCorners(next)
        // Update corners in the reordered state
        setCorners(ordered)
        // The copy is for people whose photo has nothing rectangular in it —
        // better to say so than to hand them a wrong number.
        if (commitPlane(ordered)) setStep('length')
      }
      setCalibErr('')
      return
    }

    if (step === 'calibrate' && method === 'circle') {
      if (!circleRef || !circleRef.circleMm > 0) {
        setCalibErr('Enter the real diameter of the circle object.')
        return
      }
      if (circlePoints.length >= 4) {
        setCalibErr('Four circle points are placed. Drag one to fix it, or tap Retake circle points.')
        return
      }
      const next = [...circlePoints, p]
      setCirclePoints(next)
      if (next.length === 4) {
        // Reorder circle points for homography computation
        const ordered = reorderCirclePoints(next)
        setCirclePoints(ordered)
        // Compute homography from the circle points using the known diameter
        const H = circleH
        if (H) {
          setLength(Math.round(planeMm(H, { x: 0, y: 0 }, { x: 1, y: 0 })))
          setWidth(Math.round(planePerpendicularMm(H, { a: { x: 0, y: 0 }, b: { x: 1, y: 0 } })))
          setStep('length')
        }
      }
      setCalibErr('')
      return
    }

    if (pending.length === 0) { setPending([p]); return }
    const a = pending[0]
    setPending([])
    const px = measureOf(a, p)
    if (px < 4) return // a slip of the finger, not a measurement

    if (step === 'calibrate') {
      if (!scaleReady || method !== 'flat') return
      const img = imgRef.current
      const diag = img ? Math.hypot(img.naturalWidth, img.naturalHeight) : 0
      if (diag > 0 && px < diag * MIN_CALIB_FRAC) {
        setCalibErr('That line covers too little of the photo to scale from — pick a bigger object, like a door or sheet.')
        return
      }
      // The frame width makes a bad scale obvious: "photo ≈ 6.5 m wide" next to
      // a close-up of one slab is the user's cue to recalibrate.
      const next = { method: 'flat', mmPerPx: flatRefMm / px, refMm: flatRefMm, frameMm: Math.round(flatRefMm * (img ? img.naturalWidth : 0) / px) }
      setRef(next)
      onCalib(next)
      setCalibErr('')
      setStep('length')
      return
    }
    if (step === 'length') {
      setLength(mmOf({ a, b: p }))
      setLengthLine({ a, b: p })
      setStep(mode === 'length' ? 'done' : 'width')
      return
    }
    if (step === 'width') {
      setWidth(widthMmOf(lengthLine, { a, b: p }))
      setWidthLine({ a, b: p })
      setStep('done')
    }
  }

  const onDown = (e) => {
    const p = pointAt(e)
    if (!p) return
    const hit = nearestEnd(p)
    if (hit) {
      setDrag(hit)
      setCursor(p)
      e.currentTarget.setPointerCapture?.(e.pointerId)
      return
    }
    tapAt(p)
    setCursor(p)
  }

  const onMove = (e) => {
    const p = pointAt(e)
    if (!p) return
    setCursor(p)
    if (drag) moveTo(drag, p)
  }

  const onUp = (e) => {
    setDrag(null)
    e.currentTarget.releasePointerCapture?.(e.pointerId)
  }

  const undo = () => {
    if (method === 'plane' && step === 'calibrate' && corners.length) {
      setCorners(corners.slice(0, -1))
      setCalibErr('')
      return
    }
    if (method === 'circle' && step === 'calibrate' && circlePoints.length) {
      setCirclePoints(circlePoints.slice(0, -1))
      setCalibErr('')
      return
    }
    if (pending.length) { setPending([]); return }
    if (step === 'width') { setWidth(null); setWidthLine(null); setStep('length'); return }
    if (step === 'done') {
      if (width) { setWidth(null); setWidthLine(null); setStep('width'); return }
      setLength(null); setLengthLine(null); setStep('length'); return
    }
    if (step === 'length' && scaleReady) { setStep('calibrate'); return }
  }

  // A new scale makes every measured line wrong, so they go too. Keeping them
  // would let "Use size" apply a length taken at the old scale.
  const recalibrate = () => {
    setRef(null)
    setCorners([])
    onCalib(null)
    setStep('calibrate')
    setPending([])
    setLength(null); setLengthLine(null)
    setWidth(null); setWidthLine(null)
    setCalibErr('')
  }

  const switchMethod = (next) => {
    if (next === method) return
    setMethod(next)
    setRef(null)
    setCorners([])
    onCalib(null)
    setStep('calibrate')
    setPending([])
    setLength(null); setLengthLine(null)
    setWidth(null); setWidthLine(null)
    setCalibErr('')
  }

  // A dragged corner can invalidate the surface; stale millimetres from the
  // previous homography must not become a listing size.
  const ready = scaleReady && length > 0 && (mode === 'length' || width > 0)

  const instruction = useMemo(() => {
    if (step === 'calibrate') {
      if (method === 'plane') {
        if (!(rect.w > 0 && rect.h > 0)) return 'Type the rectangle’s real width and height.'
        if (corners.length === 0) return `Tap the four corners of the ${rect.label.toLowerCase()} in order, starting top-left.`
        if (corners.length < 4) return `Corner ${corners.length + 1} of 4 — next is the ${CORNER_NAMES[corners.length]}.`
        return 'Drag a corner until the outline sits on the rectangle.'
      }
      if (method === 'circle') {
        if (!circleRef) return 'Enter the real diameter of the circle object.'
        if (!circleDiameter) return `Place 4 points around the ${circleDiameter}mm circle object.`
        if (circlePoints.length === 0) return `Tap the first point on/around the circle.`
        if (circlePoints.length < 4) return `Circle point ${circlePoints.length + 1} of 4 — next is anywhere on/around the circle.`
        return 'Drag a circle point to fix its position, or tap Retake circle points.'
      }
      if (!refId) return 'Choose the known length you measured in the photo.'
      return scaleReady
        ? `Tap the two ends of the ${flatRefLabel.toLowerCase()} in the photo.`
        : 'Type the real length of the reference object first.'
    }
    if (step === 'length') return `Tap the two ends of the ${material.toLowerCase()}${method === 'plane' ? ' on the same surface as the rectangle' : method === 'circle' ? ' using the circle reference' : ''}, then drag an end to fine-tune.`
    if (step === 'width') return 'Now tap across the width.'
    return 'Size measured. Drag an end to adjust, or tap Undo to redo a line.'
  }, [step, method, material, scaleReady, refId, flatRefLabel, rect, circleRef, circleDiameter, circlePoints])

  const line = (l, dashed) => l && (
    <line x1={l.a.x} y1={l.a.y} x2={l.b.x} y2={l.b.y} stroke="#ffd400" strokeWidth="1.6"
      vectorEffect="non-scaling-stroke" strokeLinecap="round"
      {...(dashed ? { strokeDasharray: '6 5' } : {})} />
  )

  const end = (p) => p && (
    <circle cx={p.x} cy={p.y} r="0.013" fill="#ffd400" stroke="#1f1f1f" strokeWidth="0.004"
      vectorEffect="non-scaling-stroke" />
  )

  const label = (l, text) => l && (
    <span className="measure-label" style={{
      left: `${((l.a.x + l.b.x) / 2) * 100}%`,
      top: `${((l.a.y + l.b.y) / 2) * 100}%`,
    }}>{text}</span>
  )

  // A line being dragged, or one half-drawn, reads out live.
  const preview = pending.length === 1 && cursor ? { a: pending[0], b: cursor } : null
  const previewMm = mmOf(preview)
  const showCorners = method === 'plane' && corners.length > 0

  return (
    <div className="crop-modal measure-modal" role="dialog" aria-modal="true"
      aria-label={`Measure ${material}`} onClick={onClose}>
      <div className="crop-view measure-view" onClick={e => e.stopPropagation()}>
        <div className="measure-stage">
          <div className="measure-img-wrap"
            onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp}
            onPointerLeave={() => { if (!drag) setCursor(null) }}>
            <img ref={imgRef} src={src} alt={`${material} photo with the measuring points`}
              onDragStart={e => e.preventDefault()} draggable="false" />
            <svg className="measure-svg" viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden="true">
              {showCorners && corners.length >= 2 && (
                <polygon points={corners.map(c => `${c.x},${c.y}`).join(' ')}
                  fill="rgba(90,209,255,0.08)" stroke="#5ad1ff" strokeWidth="1.2"
                  vectorEffect="non-scaling-stroke" strokeDasharray={corners.length < 4 ? '5 4' : 'none'} />
              )}
              {showCorners && corners.map((c, i) => (
                <circle key={i} cx={c.x} cy={c.y} r="0.011" fill="#5ad1ff" stroke="#101010" strokeWidth="0.004"
                  vectorEffect="non-scaling-stroke" />
              ))}
              {line(lengthLine)}
              {line(widthLine)}
              {preview && line(preview, true)}
              {end(lengthLine?.a)}{end(lengthLine?.b)}
              {end(widthLine?.a)}{end(widthLine?.b)}
              {pending.length === 1 && end(pending[0])}
            </svg>
            {showCorners && corners.map((c, i) => (
              <span key={i} className="measure-corner-no" style={{ left: `${c.x * 100}%`, top: `${c.y * 100}%` }}>{i + 1}</span>
            ))}
            {lengthLine && label(lengthLine, `${fmtMetres(length)} · ${fmtFeet(length)}`)}
            {widthLine && label(widthLine, `${fmtMetres(width)} · ${fmtFeet(width)}`)}
            {preview && previewMm > 0 && label(preview, `${fmtMetres(previewMm)} · ${fmtFeet(previewMm)}`)}
          </div>
        </div>

        <div className="measure-steps" aria-live="polite">
          <span className={step === 'calibrate' ? 'mstep on' : 'mstep'}>1 · Scale</span>
          <span className={step === 'length' ? 'mstep on' : 'mstep'}>2 · Length</span>
          <span className={step === 'width' ? 'mstep on' : 'mstep'}>3 · Width</span>
        </div>

        {step === 'calibrate' ? (
          <div className="measure-ref">
            <div className="measure-methods" role="group" aria-label="How the photo was taken">
              <button type="button" className={method === 'plane' ? 'mstep on' : 'mstep'} onClick={() => switchMethod('plane')}>
                4 corners · any angle
              </button>
              <button type="button" className={method === 'flat' ? 'mstep on' : 'mstep'} onClick={() => switchMethod('flat')}>
                2 taps · phone square to the face
              </button>
            </div>

            {method === 'plane' ? (
              <>
                <label>Known rectangle on the surface
                  <select value={rectId} onChange={e => { setRectId(e.target.value); setCorners([]); setCalibErr('') }}>
                    {RECTANGLES.map(r => <option key={r.id} value={r.id}>{r.label}</option>)}
                    <option value="custom">Custom rectangle…</option>
                  </select>
                </label>
                {rectId === 'custom' && (
                  <div className="measure-custom">
                    <label>Width
                      <input type="number" min="0" step="1" inputMode="decimal" value={customW}
                        placeholder="e.g. 300" onChange={e => setCustomW(e.target.value)} />
                    </label>
                    <label>Height
                      <input type="number" min="0" step="1" inputMode="decimal" value={customH}
                        placeholder="e.g. 200" onChange={e => setCustomH(e.target.value)} />
                    </label>
                    <span className="mono small muted">mm</span>
                    {(customW !== '' || customH !== '') && !(rect.w > 0 && rect.h > 0) && (
                      <span className="err" role="alert">Both sides must be above zero.</span>
                    )}
                  </div>
                )}
                <span className="mono small muted">
                  {corners.length === 0
                    ? 'Lay an A4 sheet, tile or brick face on the surface you are measuring — it does not have to be the whole object.'
                    : `${corners.length} of 4 corners · ${rect.w} × ${rect.h} mm`}
                </span>
                {corners.length > 0 && (
                  <button type="button" className="crop-toggle" onClick={() => { setCorners([]); setCalibErr('') }}>Retake corners</button>
                )}
                {calibErr && <span className="err" role="alert">{calibErr}</span>}
              </>
            ) : (
              <>
                <label>Known length
                  <select value={refId} onChange={e => { setRefId(e.target.value); setCalibErr('') }}>
                    <option value="" disabled>Choose a reference…</option>
                    {REFERENCES.map(r => <option key={r.id} value={r.id}>{r.label}</option>)}
                    <option value="custom">Custom length…</option>
                  </select>
                </label>
                {refId === 'custom' && (
                  <div className="measure-custom">
                    <label>Reference length
                      <input type="number" min="0" step="0.1" inputMode="decimal" value={customLength}
                        placeholder="e.g. 400" onChange={e => setCustomLength(e.target.value)} />
                    </label>
                    <label>Unit
                      <select value={customUnit} onChange={e => setCustomUnit(e.target.value)}>
                        <option value="mm">mm</option>
                        <option value="cm">cm</option>
                        <option value="in">inch</option>
                      </select>
                    </label>
                    {!flatRefMm && customLength !== '' && (
                      <span className="err" role="alert">Type a length above zero.</span>
                    )}
                  </div>
                )}
                <span className="mono small muted">
                  A brick, tile or sheet in the photo works best. Only exact with the phone square to the face — switch to 4 corners if you shot at an angle.
                </span>
                {calibErr && <span className="err" role="alert">{calibErr}</span>}
              </>
            )}
          </div>
        ) : (
          <div className="measure-ref">
            <span className="mono small muted">
              {method === 'plane'
                ? `Surface set by a ${rect.w} × ${rect.h} mm ${(rect.label || 'rectangle').replace(/ — .*/, '')} · ${corners.length} corners`
                : `Scale: ${mmPerPx.toFixed(2)} mm per pixel · reference ${ref?.refMm} mm${ref?.frameMm ? ` · photo ≈ ${fmtMetres(ref.frameMm)} wide` : ''}`}
            </span>
            {method === 'plane' && calibErr && <span className="err" role="alert">{calibErr}</span>}
            <button type="button" className="crop-toggle" onClick={recalibrate}>Recalibrate</button>
          </div>
        )}

        <div className="crop-view-bar measure-bar">
          <span>{instruction}</span>
          <span className="crop-actions">
            <button type="button" className="crop-toggle" onClick={undo}>Undo</button>
            <button type="button" className="crop-toggle" onClick={onClose}>Cancel</button>
            <button type="button" className="crop-close" disabled={!ready} onClick={() => onApply({
              length_mm: Math.round(length || 0),
              ...(mode === 'length' ? {} : { width_mm: Math.round(width || 0) }),
            })}>Use size</button>
            {mode === 'volume' && (
              <span className="mono small muted measure-note">Apply the size, then type the height on the card.</span>
            )}
          </span>
        </div>
      </div>
    </div>
  )
}

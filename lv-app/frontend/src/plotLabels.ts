import { OrthographicCamera, Vector2, Vector3 } from 'three'

export type FontMetrics = Pick<CanvasRenderingContext2D, 'font' | 'measureText'>
export type Ink = ReturnType<typeof measureInk>
type Rect = {left: number; right: number; top: number; bottom: number}
type OuterEdge = {point: Vector2; normal: Vector2}

export const AXES = ['x', 'y', 'z'] as const
export const AXIS_COLORS = ['#e54d52', '#15994c', '#2175ed'] as const
export const FRAME_WIDTH = 1300
export const FRAME_HEIGHT = 1000
const FRAME: Rect = {left: 16, right: FRAME_WIDTH - 16, top: 161, bottom: FRAME_HEIGHT - 16}

export function pointFont(size: number, italic = false) {
  const family = italic ? 'KaTeX_Math' : 'KaTeX_Main'
  return `${italic ? 'italic ' : ''}${size * 4 / 3}px ${family}, "Times New Roman", serif`
}

export function measureInk(context: FontMetrics, value: string, font: string) {
  context.font = font
  const {
    actualBoundingBoxLeft: left, actualBoundingBoxRight: right,
    actualBoundingBoxAscent: ascent, actualBoundingBoxDescent: descent,
  } = context.measureText(value)
  return {
    value, font, center: new Vector2(), width: left + right, height: ascent + descent,
    baselineOffset: new Vector2((left - right) / 2, (ascent - descent) / 2),
  }
}

export function normalRadius(ink: Ink, normal: Vector2) {
  return (ink.width * Math.abs(normal.x) + ink.height * Math.abs(normal.y)) / 2
}

function inkRect({center, width, height}: Ink): Rect {
  return {left: center.x - width / 2, right: center.x + width / 2,
    top: center.y - height / 2, bottom: center.y + height / 2}
}

function pointRect(points: Vector2[], margin: number): Rect {
  return {
    left: Math.min(...points.map(p => p.x)) - margin, right: Math.max(...points.map(p => p.x)) + margin,
    top: Math.min(...points.map(p => p.y)) - margin, bottom: Math.max(...points.map(p => p.y)) + margin,
  }
}

// In center coordinates each existing glyph box becomes a forbidden rectangle.
// The closest permitted point is the preferred point, an edge projection, or
// an intersection of edges (including the sloping outer edge of the plot).
function placeInk(ink: Ink, occupied: Rect[], area: Rect, clearance: number, edge?: OuterEdge) {
  const w = ink.width / 2, h = ink.height / 2
  const left = area.left + w, right = area.right - w, top = area.top + h, bottom = area.bottom - h
  if (left > right || top > bottom) return false
  const blocked = occupied.map(r => ({left: r.left - w - clearance, right: r.right + w + clearance,
    top: r.top - h - clearance, bottom: r.bottom + h + clearance}))
  const xs = new Set([left, right, Math.max(left, Math.min(right, ink.center.x))])
  const ys = new Set([top, bottom, Math.max(top, Math.min(bottom, ink.center.y))])
  for (const r of blocked) {
    xs.add(r.left)
    xs.add(r.right)
    ys.add(r.top)
    ys.add(r.bottom)
  }
  let bestCost = Infinity
  const best = new Vector2()
  const threshold = edge ? edge.point.dot(edge.normal) + normalRadius(ink, edge.normal) + 3 : 0
  const choose = (x: number, y: number) => {
    if (x < left || x > right || y < top || y > bottom) return
    if (edge && x * edge.normal.x + y * edge.normal.y < threshold - 1e-8) return
    const cost = (x - ink.center.x) ** 2 + 1.6 * (y - ink.center.y) ** 2
    if (cost >= bestCost || blocked.some(r => x > r.left && x < r.right && y > r.top && y < r.bottom)) return
    bestCost = cost
    best.set(x, y)
  }
  for (const x of xs) {
    for (const y of ys) choose(x, y)
    if (edge && Math.abs(edge.normal.y) > 1e-8) choose(x, (threshold - x * edge.normal.x) / edge.normal.y)
  }
  if (edge && Math.abs(edge.normal.x) > 1e-8) {
    for (const y of ys) choose((threshold - y * edge.normal.y) / edge.normal.x, y)
  }
  if (!Number.isFinite(bestCost)) return false
  ink.center.copy(best)
  occupied.push(inkRect(ink))
  return true
}

export function projectedBasis(camera: OrthographicCamera) {
  const right = new Vector3().setFromMatrixColumn(camera.matrixWorld, 0)
  const up = new Vector3().setFromMatrixColumn(camera.matrixWorld, 1)
  return AXES.map(name => new Vector2(right[name], -up[name]))
}

export function cornerTriad(context: FontMetrics, camera: OrthographicCamera, size: number) {
  const origin = new Vector2(1108, 870)
  const basis = projectedBasis(camera)
  const towardViewer = new Vector3().setFromMatrixColumn(camera.matrixWorld, 2)
  const arrows = AXES.map((name, index) => {
    const vector = basis[index]
    const endOn = vector.length() < 0.001
    const tip = origin.clone().addScaledVector(vector, endOn ? 0 : 72)
    const direction = endOn ? new Vector2(-1, 0) : vector.clone().normalize()
    const normal = new Vector2(-direction.y, direction.x)
    const headLength = Math.min(9, tip.distanceTo(origin) * 0.45)
    const base = tip.clone().addScaledVector(direction, -headLength)
    const head = [tip, base.clone().addScaledVector(normal, headLength * 0.45),
      base.clone().addScaledVector(normal, -headLength * 0.45)]
    const label = measureInk(context, name, pointFont(size, true))
    label.center.copy(tip).addScaledVector(direction, 6 + normalRadius(label, direction))
    return {name, color: AXIS_COLORS[index], tip, head, label, endOn, shaftWidth: 3, towardViewer: towardViewer[name] > 0}
  })
  // At a side-on view two positive axes can project onto the same ray.
  // Expose the rear color along the shaft and head without moving either tip.
  for (const [i, first] of arrows.entries()) {
    for (const second of arrows.slice(i + 1)) {
      if (first.endOn || second.endOn) continue
      const a = first.tip.clone().sub(origin), b = second.tip.clone().sub(origin)
      if (Math.abs(a.cross(b)) > 1e-6 || a.dot(b) <= 0) continue
      const rear = a.length() >= b.length() - 1e-8 ? first : second
      rear.shaftWidth = 7
      for (const corner of rear.head.slice(1)) corner.sub(rear.tip).multiplyScalar(1.5).add(rear.tip)
    }
  }
  const paintOrder = [...arrows].sort((a, b) => Number(a.endOn) - Number(b.endOn) || b.shaftWidth - a.shaftWidth)
  const occupied = arrows.map(a => pointRect([origin, ...a.head], a.endOn ? 5 : 1.5))
  for (const {label} of arrows) placeInk(label, occupied, FRAME, 4)
  return {origin, arrows, paintOrder}
}

type TickAxis = {
  line: {from: Vector2; to: Vector2}; edgeNormal: Vector2
  ticks: Ink[]
}

export function placeTickLabels(axes: TickAxis[], triad: ReturnType<typeof cornerTriad>) {
  const occupied = triad.arrows.flatMap(a => [inkRect(a.label), pointRect([triad.origin, ...a.head], 5)])
  return axes.every(axis => axis.ticks.every(tick =>
    placeInk(tick, occupied, FRAME, 12, {point: axis.line.from, normal: axis.edgeNormal})))
}

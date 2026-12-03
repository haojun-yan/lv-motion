import { memo, useLayoutEffect, useRef, useState } from 'react'
import {
  AmbientLight,
  BackSide,
  Box3,
  BufferGeometry,
  DirectionalLight,
  Float32BufferAttribute,
  FrontSide,
  Mesh,
  MeshPhongMaterial,
  OrthographicCamera,
  Scene,
  Vector2,
  Vector3,
  WebGLRenderer,
} from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { InlineMath } from './math'
import {
  AXES, AXIS_COLORS, FRAME_HEIGHT, FRAME_WIDTH, cornerTriad, measureInk, normalRadius,
  placeTickLabels, pointFont, projectedBasis, type FontMetrics, type Ink,
} from './plotLabels'

export interface MeshData { positions: number[]; indices: number[] }
export interface Surfaces { endo: MeshData; epi: MeshData }
export type SurfaceMode = 'endo' | 'epi' | 'whole'
export interface ViewSettings {
  unit?: string
  azimuth: number
  elevation: number
  titleSize: number
  tickSize: number
  axisSize: number
  endoColor: string
  epiColor: string
  endoOpacity: number
  epiOpacity: number
}

interface ViewportProps {
  surfaces: Surfaces
  view: ViewSettings
  mode: SurfaceMode
  time: number
  dark?: boolean
  target?: Surfaces
  showRegistered?: boolean
  interactive?: boolean
  boundsSource?: Surfaces[]
}

type Surface = keyof Surfaces
type Segment = { from: Vector2; to: Vector2 }
type AxisLayout = {
  line: Segment
  normal: Vector2
  edgeNormal: Vector2
  ticks: Array<Ink & { coordinate: number; line: Segment }>
}

const SURFACES = ['endo', 'epi'] as const
const PLOT_BACKGROUND = '#fcfcfc'
const CAPTION_CENTER = new Vector2(FRAME_WIDTH / 2, 112)
const TICK_BAR_LENGTH = 10
const TICK_GAP = 12

function directionFromView({ azimuth, elevation }: ViewSettings) {
  const az = azimuth * Math.PI / 180
  const el = Math.max(-89.99, Math.min(89.99, elevation)) * Math.PI / 180
  return new Vector3(Math.cos(el) * Math.sin(az), -Math.cos(el) * Math.cos(az), Math.sin(el))
}

function cameraFor(center: Vector3, direction: Vector3, span: number) {
  const distance = Math.max(span * 4, 20)
  const camera = new OrthographicCamera(-1, 1, 1, -1, 0.01, distance * 3)
  camera.up.set(0, 0, 1)
  camera.position.copy(center).addScaledVector(direction, distance)
  camera.lookAt(center)
  camera.updateMatrixWorld()
  return camera
}

function setProjection(camera: OrthographicCamera, width: number, height: number, scale: number, center: Vector2) {
  camera.left = -center.x / scale
  camera.right = (width - center.x) / scale
  camera.top = center.y / scale
  camera.bottom = (center.y - height) / scale
  camera.updateProjectionMatrix()
}

function project(point: Vector3, camera: OrthographicCamera, width: number, height: number) {
  const projected = point.clone().project(camera)
  return new Vector2((projected.x + 1) * width / 2, (1 - projected.y) * height / 2)
}

function meshBounds(source: Surfaces[]) {
  const bounds = new Box3()
  const point = new Vector3()
  for (const surfaces of source) {
    for (const surface of SURFACES) {
      const { positions } = surfaces[surface]
      for (let offset = 0; offset < positions.length; offset += 3) {
        bounds.expandByPoint(point.fromArray(positions, offset))
      }
    }
  }
  return bounds
}

function plotBounds(source: Surfaces[]) {
  const bounds = meshBounds(source)
  if (bounds.isEmpty()) bounds.set(new Vector3(), new Vector3())
  const size = bounds.getSize(new Vector3())
  const extent = Math.max(size.x, size.y, size.z) || 1
  const padding = new Vector3(...AXES.map(axis => 0.05 * Math.max(size[axis], 0.1 * extent)) as [number, number, number])
  bounds.expandByVector(padding)
  const center = bounds.getCenter(new Vector3())
  for (const axis of AXES) center[axis] = 10 * Math.round(center[axis] / 10)
  const radius = Math.max(...AXES.map(axis => Math.max(center[axis] - bounds.min[axis], bounds.max[axis] - center[axis])))
  // The first and last ticks are 0.8 radii from the rounded center.
  const step = Math.max(10, 10 * Math.ceil(0.8 * radius / 10))
  return new Box3(center.clone().addScalar(-1.25 * step), center.clone().addScalar(1.25 * step))
}

function axisTicks(lower: number, upper: number) {
  const middle = 10 * Math.round((lower + upper) / 20)
  const step = 10 * Math.round((upper - lower) / 25)
  return [middle - step, middle, middle + step]
}

function spanOf(bounds: Box3) {
  return Math.max(bounds.getSize(new Vector3()).length(), 1)
}

function worldPoint(bounds: Box3, signs: readonly number[]) {
  return new Vector3(...AXES.map((axis, index) => signs[index] ? bounds.max[axis] : bounds.min[axis]) as [number, number, number])
}

const CORNERS = [
  [0, 0, 0], [0, 0, 1], [0, 1, 0], [0, 1, 1],
  [1, 0, 0], [1, 0, 1], [1, 1, 0], [1, 1, 1],
] as const

function segmentForAxis(bounds: Box3, signs: readonly number[], dimension: number) {
  const from = worldPoint(bounds, signs)
  const to = from.clone()
  to[AXES[dimension]] = bounds.max[AXES[dimension]]
  return { from, to }
}

let plotFonts: Promise<void> | undefined

function loadPlotFonts() {
  plotFonts ??= Promise.allSettled([
    document.fonts.load(pointFont(12), '0123456789.−='),
    document.fonts.load(pointFont(12, true), 'txyzXYZ'),
  ]).then(() => {})
  return plotFonts
}

function axesFor(context: FontMetrics, tickSize: number, bounds: Box3, camera: OrthographicCamera) {
  const screen = (point: Vector3) => project(point, camera, FRAME_WIDTH, FRAME_HEIGHT)
  const center = screen(bounds.getCenter(new Vector3()))
  const basis = projectedBasis(camera)
  return AXES.map((name, dimension): AxisLayout => {
    const choices = CORNERS.filter((signs) => signs[dimension] === 0).map((signs) => {
      const world = segmentForAxis(bounds, signs, dimension)
      const line = { from: screen(world.from), to: screen(world.to) }
      const midpoint = line.from.clone().lerp(line.to, 0.5)
      return { world, line, midpoint, signs, score: name === 'z' ? -midpoint.x : midpoint.y }
    })
    choices.sort((first, second) => second.score - first.score)
    const { world, line, midpoint, signs } = choices[0]
    const tangent = line.to.clone().sub(line.from).normalize()
    if (tangent.lengthSq() < 1e-6) tangent.set(name === 'z' ? 0 : 1, name === 'z' ? 1 : 0)
    const edgeNormal = new Vector2(-tangent.y, tangent.x)
    if (midpoint.clone().sub(center).dot(edgeNormal) < 0) edgeNormal.negate()
    // Bottom ticks continue the vertical grid lines. At a vertical silhouette
    // edge, continue its most leftward horizontal grid line instead.
    let normal = new Vector2(0, 1)
    if (name === 'z') {
      const outward = basis.slice(0, 2).map((v, i) => v.clone().multiplyScalar(signs[i] ? 1 : -1))
      outward.sort((a, b) => Math.abs(a.x - b.x) < 1e-8 ? a.y - b.y : a.x - b.x)
      normal = outward[0].normalize()
    }
    if (normal.dot(edgeNormal) < 0.18) normal = edgeNormal.clone()
    const ticks = axisTicks(bounds.min[name], bounds.max[name]).map((value) => {
      const point = world.from.clone()
      point[name] = value
      const from = screen(point)
      const to = from.clone().addScaledVector(normal, TICK_BAR_LENGTH)
      const ink = measureInk(context, String(value).replace('-', '−'), pointFont(tickSize))
      if (name === 'z') {
        ink.center.set(to.x - TICK_GAP - ink.width / 2, to.y)
      } else {
        ink.center.copy(to).addScaledVector(normal, TICK_GAP + normalRadius(ink, normal))
        ink.center.x += Math.sign(midpoint.x - center.x) * ink.width * 0.36
      }
      return { ...ink, coordinate: value, line: { from, to } }
    })
    return { line, normal, edgeNormal, ticks }
  })
}

export function createPlotLayout(context: FontMetrics, view: ViewSettings, source: Surfaces[]) {
  const bounds = plotBounds(source)
  const direction = directionFromView(view)
  const camera = cameraFor(bounds.getCenter(new Vector3()), direction, spanOf(bounds))
  const center = new Vector2(FRAME_WIDTH / 2, FRAME_HEIGHT / 2)
  // The unit-scale projection measures the world box in the requested camera plane.
  setProjection(camera, FRAME_WIDTH, FRAME_HEIGHT, 1, center)
  const corners = CORNERS.map((signs) => project(worldPoint(bounds, signs), camera, FRAME_WIDTH, FRAME_HEIGHT))
  const horizontal = corners.map(({ x }) => x)
  const vertical = corners.map(({ y }) => y)
  const scale = Math.min(870 / (Math.max(...horizontal) - Math.min(...horizontal)), 600 / (Math.max(...vertical) - Math.min(...vertical)))
  setProjection(camera, FRAME_WIDTH, FRAME_HEIGHT, scale, center)
  const triad = cornerTriad(context, camera, Math.min(72, Math.max(8, view.axisSize)))
  let size = Math.min(48, Math.max(8, view.tickSize))
  while (size >= 0.25) {
    const axes = axesFor(context, size, bounds, camera)
    if (placeTickLabels(axes, triad)) return {camera, axes, bounds, direction, triad}
    // Long absolute coordinates can exhaust the available margin. Re-measure
    // all nine glyph boxes at the new size without changing camera or tick marks.
    size *= 0.85
  }
  throw new Error('The coordinate labels could not fit within the plot frame.')
}

function strokeSegments(context: CanvasRenderingContext2D, lines: Segment[], color: string, width: number) {
  context.strokeStyle = color
  context.lineWidth = width
  context.beginPath()
  for (const { from, to } of lines) {
    context.moveTo(from.x, from.y)
    context.lineTo(to.x, to.y)
  }
  context.stroke()
}

function drawInk(context: CanvasRenderingContext2D, { value, font, center, baselineOffset }: Ink) {
  context.font = font
  context.fillText(value, center.x + baselineOffset.x, center.y + baselineOffset.y)
}

type PlotLayout = ReturnType<typeof createPlotLayout>

function chartGeometry({camera, bounds, direction, axes}: PlotLayout) {
  const screen = (point: Vector3) => project(point, camera, FRAME_WIDTH, FRAME_HEIGHT)
  const rear = AXES.map((axis) => direction[axis] < 0 ? 1 : 0)
  const planeFills = ['#f9f9fa', '#fafafb', '#fdfdfe']
  const planes: Array<{points: Vector2[], fill: string}> = []
  const grid: Segment[] = []
  const edges: Segment[] = []
  for (const [dimension, axis] of AXES.entries()) {
    const inPlane = AXES.filter((item) => item !== axis)
    const corners = CORNERS.filter((signs) => signs[dimension] === rear[dimension])
    const points = [corners[0], corners[1], corners[3], corners[2]].map((signs) => screen(worldPoint(bounds, signs)))
    planes.push({points, fill: planeFills[dimension]})
    for (const [start, end] of [[0, 1], [1, 2], [2, 3], [3, 0]]) edges.push({ from: points[start], to: points[end] })
    for (const [index, tickAxis] of inPlane.entries()) {
      const otherAxis = inPlane[1 - index]
      for (const {coordinate} of axes[AXES.indexOf(tickAxis)].ticks) {
        const from = worldPoint(bounds, rear)
        from[tickAxis] = coordinate
        from[otherAxis] = bounds.min[otherAxis]
        const to = from.clone()
        to[otherAxis] = bounds.max[otherAxis]
        grid.push({ from: screen(from), to: screen(to) })
      }
    }
  }
  return {planes, grid, edges}
}

function chartBackground(canvas: HTMLCanvasElement, layout: PlotLayout) {
  const context = contextFor(canvas)
  const {planes, grid, edges} = chartGeometry(layout)
  const {axes} = layout
  context.fillStyle = PLOT_BACKGROUND
  context.fillRect(0, 0, FRAME_WIDTH, FRAME_HEIGHT)
  for (const {points, fill} of planes) {
    context.beginPath()
    context.moveTo(points[0].x, points[0].y)
    for (const point of points.slice(1)) context.lineTo(point.x, point.y)
    context.closePath()
    context.fillStyle = fill
    context.fill()
  }
  strokeSegments(context, grid, '#e5e6e9', 1)
  strokeSegments(context, edges, '#a4a7ad', 1.25)
  strokeSegments(context, axes.map(({ line }) => line), '#18191b', 1.8)
  context.fillStyle = '#111214'
  for (const { ticks } of axes) {
    strokeSegments(context, ticks.map(({ line }) => line), '#18191b', 1.4)
    for (const tick of ticks) drawInk(context, tick)
  }
  const {origin, paintOrder} = layout.triad
  for (const {tip, head, color, shaftWidth, endOn, towardViewer, label} of paintOrder) {
    context.fillStyle = color
    if (endOn) {
      context.strokeStyle = color
      context.lineWidth = 2
      context.beginPath()
      context.arc(origin.x, origin.y, 5, 0, Math.PI * 2)
      context.fillStyle = PLOT_BACKGROUND
      context.fill()
      context.fillStyle = color
      context.stroke()
      if (towardViewer) {
        context.beginPath()
        context.arc(origin.x, origin.y, 1.6, 0, Math.PI * 2)
        context.fill()
      } else {
        strokeSegments(context, endOnCross(origin), color, 1.5)
      }
    } else {
      strokeSegments(context, [{from: origin, to: tip}], color, shaftWidth)
      context.beginPath()
      context.moveTo(head[0].x, head[0].y)
      for (const p of head.slice(1)) context.lineTo(p.x, p.y)
      context.closePath()
      context.fill()
    }
    drawInk(context, label)
  }
}

function endOnCross(p: Vector2) {
  return [-1, 1].map(sign => ({
    from: new Vector2(p.x - 2.6, p.y - sign * 2.6),
    to: new Vector2(p.x + 2.6, p.y + sign * 2.6),
  }))
}

function timeCaptionValue(time: number) {
  return '= ' + time.toFixed(3)
}

function PlotMath({tex, center, width, height, size, color, axis}: {
  tex: string; center: Vector2; width: number; height: number; size: number; color?: string; axis?: string
}) {
  return <foreignObject x={center.x - width / 2} y={center.y - height / 2} width={width} height={height}
    overflow="visible" data-plot-variable={axis} data-plot-caption={axis ? undefined : ''}>
    <div className="plot-math-label" style={{fontSize: size * 4 / 3, color}}><InlineMath tex={tex} /></div>
  </foreignObject>
}

const PreviewAxes = memo(function PreviewAxes({layout, titleSize, axisSize}: {layout: PlotLayout; titleSize: number; axisSize: number}) {
  const {planes, grid, edges} = chartGeometry(layout)
  const lines = (segments: Segment[]) => segments.map(({from,to}) => `M${from.x} ${from.y}L${to.x} ${to.y}`).join(' ')
  const ink = ({value,font,center,baselineOffset}: Ink, key: string) =>
    <text key={key} x={center.x + baselineOffset.x} y={center.y + baselineOffset.y} style={{font}}>{value}</text>
  return <svg aria-hidden="true" viewBox={`0 0 ${FRAME_WIDTH} ${FRAME_HEIGHT}`} preserveAspectRatio="xMidYMid meet"
    style={{position:'absolute',inset:0,width:'100%',height:'100%',pointerEvents:'none'}} fill="#111214">
    {planes.map(({points,fill},i) => <polygon key={i} fill={fill} points={points.map(p => p.x + ',' + p.y).join(' ')} />)}
    <path d={lines(grid)} fill="none" stroke="#e5e6e9" strokeWidth={1} />
    <path d={lines(edges)} fill="none" stroke="#a4a7ad" strokeWidth={1.25} />
    {layout.axes.map(({line,ticks},i) => <g key={i} data-plot-axis={AXES[i]}>
      <path d={lines([line])} fill="none" stroke="#18191b" strokeWidth={1.8} />
      <path d={lines(ticks.map(tick => tick.line))} fill="none" stroke="#18191b" strokeWidth={1.4} />
      {ticks.map((tick,j) => ink(tick,'tick-'+j))}
    </g>)}
    <g data-coordinate-triad="">
      {layout.triad.paintOrder.map(({name, tip, color, head, shaftWidth, endOn, towardViewer, label}) => <g key={name} fill={color}>
        {endOn ? <>
          <circle cx={layout.triad.origin.x} cy={layout.triad.origin.y} r={5} fill={PLOT_BACKGROUND} stroke={color} strokeWidth={2}/>
          {towardViewer ? <circle cx={tip.x} cy={tip.y} r={1.6}/> :
            <path d={lines(endOnCross(tip))} stroke={color} strokeWidth={1.5}/>}
        </> : <>
          <path d={lines([{from:layout.triad.origin,to:tip}])} stroke={color} strokeWidth={shaftWidth}/>
          <polygon points={head.map(p => p.x + ',' + p.y).join(' ')}/>
        </>}
        <PlotMath tex={name} center={label.center} width={label.width} height={label.height} size={axisSize} color={color} axis={name} />
      </g>)}
    </g>
    <PlotMath tex={'t ' + timeCaptionValue(0)} center={CAPTION_CENTER} width={titleSize * 7} height={titleSize * 2}
      size={titleSize} color="#111214" />
  </svg>
})

function drawCaption(context: CanvasRenderingContext2D, view: ViewSettings, time: number) {
  const italic = measureInk(context, 't', pointFont(view.titleSize, true))
  const value = measureInk(context, timeCaptionValue(time), pointFont(view.titleSize))
  const gap = view.titleSize * 0.32
  const start = CAPTION_CENTER.x - (italic.width + gap + value.width) / 2
  italic.center.set(start + italic.width / 2, CAPTION_CENTER.y)
  value.center.set(start + italic.width + gap + value.width / 2, CAPTION_CENTER.y)
  // Use a common baseline for the math italic variable and its numeric value.
  italic.center.y += value.baselineOffset.y - italic.baselineOffset.y
  context.fillStyle = '#111214'
  drawInk(context, italic)
  drawInk(context, value)
}

function contextFor(canvas: HTMLCanvasElement) {
  const context = canvas.getContext('2d', { alpha: false })
  if (!context) throw new Error('The browser could not start the plot canvas.')
  return context
}

function makeCanvas(width: number, height: number) {
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  return canvas
}

function createSurface() {
  const geometry = new BufferGeometry()
  const front = new Mesh(geometry, new MeshPhongMaterial({
    side: FrontSide, transparent: true, depthWrite: false, shininess: 18, specular: 0x252525,
  }))
  const back = new Mesh(geometry, front.material.clone())
  back.material.side = BackSide
  front.frustumCulled = false
  back.frustumCulled = false
  let indices: number[] | undefined
  let positions: number[] | undefined
  return {
    front, back,
    setMesh(data: MeshData) {
      if (indices !== data.indices) {
        geometry.setIndex(data.indices)
        indices = data.indices
      }
      if (positions === data.positions) return
      const attribute = geometry.getAttribute('position')
      if (attribute && attribute.array.length === data.positions.length) {
        attribute.array.set(data.positions)
        attribute.needsUpdate = true
      } else {
        geometry.setAttribute('position', new Float32BufferAttribute(data.positions, 3))
        geometry.deleteAttribute('normal')
      }
      geometry.computeVertexNormals()
      positions = data.positions
    },
    dispose() {
      geometry.dispose()
      front.material.dispose()
      back.material.dispose()
    },
  }
}

function createSurfaceScene() {
  const renderer = new WebGLRenderer({ alpha: true, antialias: true, premultipliedAlpha: true })
  renderer.setClearColor(0x000000, 0)
  const scene = new Scene()
  const endo = createSurface()
  const epi = createSurface()
  epi.back.renderOrder = 1
  endo.back.renderOrder = 2
  endo.front.renderOrder = 3
  epi.front.renderOrder = 4
  scene.add(endo.front, endo.back, epi.front, epi.back)
  const key = new DirectionalLight(0xffffff, 2.25)
  const fill = new DirectionalLight(0xe3ebff, 0.7)
  scene.add(new AmbientLight(0xffffff, 1.22), key, fill)
  return {
    renderer,
    draw(surfaces: Surfaces, view: ViewSettings, mode: SurfaceMode, camera: OrthographicCamera, result = false) {
      for (const label of SURFACES) {
        const item = label === 'endo' ? endo : epi
        const visible = mode === 'whole' || mode === label
        item.front.visible = visible
        item.back.visible = visible
        if (!visible) continue
        const color = label === 'endo' ? view.endoColor : view.epiColor
        const opacity = (label === 'endo' ? view.endoOpacity : view.epiOpacity) / 100
        item.front.material.color.set(color)
        item.back.material.color.set(color)
        item.front.material.opacity = Math.min(1, opacity * (result ? 1.6 : 1))
        item.back.material.opacity = Math.min(1, opacity * (result ? 1.22 : 1))
        item.setMesh(surfaces[label])
      }
      const direction = camera.getWorldDirection(new Vector3()).negate()
      const right = new Vector3().setFromMatrixColumn(camera.matrixWorld, 0)
      const up = new Vector3().setFromMatrixColumn(camera.matrixWorld, 1)
      key.position.copy(direction).addScaledVector(right, -0.4).addScaledVector(up, 0.7)
      fill.position.copy(direction).addScaledVector(right, 1.4).addScaledVector(up, -0.2)
      renderer.render(scene, camera)
    },
    dispose() {
      endo.dispose()
      epi.dispose()
      renderer.dispose()
      renderer.forceContextLoss()
    },
  }
}

function createStaticPreview(canvas: HTMLCanvasElement, container: HTMLDivElement, props: ViewportProps) {
  const context = canvas.getContext('2d', {alpha:true})
  if (!context) throw new Error('Could not create the preview canvas.')
  const source = props.boundsSource?.length ? props.boundsSource : [props.surfaces]
  const layout = createPlotLayout(context, props.view, source)
  const world = createSurfaceScene()
  function resize() {
    const rect = container.getBoundingClientRect()
    const dpr = window.devicePixelRatio || 1
    const w = Math.max(1, Math.round(rect.width * dpr))
    const h = Math.max(1, Math.round(rect.height * dpr))
    const scale = Math.min(w / FRAME_WIDTH, h / FRAME_HEIGHT)
    const plotW = Math.max(1,Math.round(FRAME_WIDTH * scale))
    const plotH = Math.max(1,Math.round(FRAME_HEIGHT * scale))
    canvas.width = w
    canvas.height = h
    world.renderer.setSize(plotW, plotH, false)
    world.draw(props.surfaces, props.view, props.mode, layout.camera)
    context!.drawImage(world.renderer.domElement, (w-plotW)/2, (h-plotH)/2)
  }
  resize()
  const observer = new ResizeObserver(resize)
  observer.observe(container)
  window.addEventListener('resize',resize)
  return {layout, dispose() {
    observer.disconnect()
    window.removeEventListener('resize',resize)
    world.dispose()
  }}
}

function createMotionPlot(canvas: HTMLCanvasElement, view: ViewSettings, mode: SurfaceMode, source: Surfaces[]) {
  canvas.width = FRAME_WIDTH
  canvas.height = FRAME_HEIGHT
  const context = contextFor(canvas)
  const background = makeCanvas(FRAME_WIDTH, FRAME_HEIGHT)
  const layout = createPlotLayout(context, view, source)
  chartBackground(background, layout)
  const world = createSurfaceScene()
  world.renderer.setSize(FRAME_WIDTH, FRAME_HEIGHT, false)
  return {
    draw(surfaces: Surfaces, time: number) {
      context.drawImage(background, 0, 0)
      world.draw(surfaces, view, mode, layout.camera)
      context.drawImage(world.renderer.domElement, 0, 0)
      drawCaption(context, view, time)
    },
    dispose: world.dispose,
  }
}

export function createFrameRenderer(view: ViewSettings, mode: SurfaceMode, boundsSource?: Surfaces[]) {
  const canvas = makeCanvas(FRAME_WIDTH, FRAME_HEIGHT)
  let plot: ReturnType<typeof createMotionPlot> | undefined
  let disposed = false
  return {
    async render(surfaces: Surfaces, time: number): Promise<Blob> {
      if (!plot) await loadPlotFonts()
      if (disposed) throw new Error('The frame renderer has been closed.')
      plot ??= createMotionPlot(canvas, view, mode, boundsSource?.length ? boundsSource : [surfaces])
      plot.draw(surfaces, time)
      return new Promise((resolve, reject) => {
        canvas.toBlob((blob) => {
          if (blob) resolve(blob)
          else reject(new Error('The browser could not encode this motion frame.'))
        }, 'image/jpeg', 0.94)
      })
    },
    dispose() {
      disposed = true
      plot?.dispose()
      plot = undefined
    },
  }
}

export function targetOutlineColor(surface: Surface, dark: boolean) {
  if (surface === 'endo') return dark ? '#d6a8ff' : '#642abb'
  return dark ? '#6be4c9' : '#006b60'
}

export function outlineFor(data: MeshData) {
  const edges = new Map<string, { first: number; second: number; adjacent: number[] }>()
  const normals: Vector3[] = []
  const start = new Vector3(), middle = new Vector3(), end = new Vector3()
  for (let offset = 0; offset < data.indices.length; offset += 3) {
    const first = data.indices[offset], second = data.indices[offset + 1], third = data.indices[offset + 2]
    start.fromArray(data.positions, first * 3)
    middle.fromArray(data.positions, second * 3).sub(start)
    end.fromArray(data.positions, third * 3).sub(start)
    normals.push(new Vector3().crossVectors(middle, end))
    for (const pair of [[first, second], [second, third], [third, first]]) {
      const low = Math.min(...pair), high = Math.max(...pair)
      const key = `${low}/${high}`
      let edge = edges.get(key)
      if (!edge) {
        edge = { first: low, second: high, adjacent: [] }
        edges.set(key, edge)
      }
      edge.adjacent.push(offset / 3)
    }
  }
  return (camera: OrthographicCamera, width: number, height: number) => {
    const direction = camera.getWorldDirection(new Vector3())
    const facing = normals.map((normal) => normal.dot(direction) <= 0)
    const neighbors = new Map<number, Set<number>>()
    for (const { first, second, adjacent } of edges.values()) {
      if (adjacent.length === 1 || adjacent.some((index) => facing[index] !== facing[adjacent[0]])) {
        for (const [vertex, neighbor] of [[first, second], [second, first]]) {
          const linked = neighbors.get(vertex)
          if (linked) linked.add(neighbor)
          else neighbors.set(vertex, new Set([neighbor]))
        }
      }
    }
    // Start at endpoints and junctions, then trace the remaining closed loops.
    const junctions = new Set([...neighbors.keys()].filter((vertex) => neighbors.get(vertex)!.size !== 2))
    const paths: Vector2[][] = []
    for (const first of [...junctions, ...neighbors.keys()]) {
      for (const neighbor of neighbors.get(first)!) {
        const vertices = [first]
        let current = first
        let next: number | undefined = neighbor
        while (next !== undefined) {
          vertices.push(next)
          neighbors.get(current)!.delete(next)
          const remaining: Set<number> = neighbors.get(next)!
          remaining.delete(current)
          current = next
          if (current === first || junctions.has(current)) break
          next = remaining.values().next().value
        }
        paths.push(vertices.map((vertex) => project(start.fromArray(data.positions, vertex * 3), camera, width, height)))
      }
    }
    return paths
  }
}

export function targetOutlinesFor(target: Surfaces | undefined, mode: SurfaceMode) {
  if (!target) return []
  const surfaces = mode === 'whole' ? SURFACES : [mode]
  return surfaces.map(surface => ({ surface, project: outlineFor(target[surface]) }))
}

function drawTargetOutline(context: CanvasRenderingContext2D, paths: Vector2[][], surface: Surface, dark: boolean) {
  context.save()
  context.setLineDash([6, 4])
  context.lineJoin = 'round'
  context.beginPath()
  for (const [first, ...rest] of paths) {
    context.moveTo(first.x, first.y)
    for (const point of rest) context.lineTo(point.x, point.y)
  }
  context.strokeStyle = dark ? '#181d27' : '#fff'
  context.lineWidth = 4.5
  context.stroke()
  context.strokeStyle = targetOutlineColor(surface, dark)
  context.lineWidth = 2.25
  context.stroke()
  context.restore()
}

function drawTriad(context: CanvasRenderingContext2D, camera: OrthographicCamera, width: number, height: number, labels: NodeListOf<HTMLSpanElement>) {
  const origin = new Vector2(54, height - 52)
  for (const [dimension, vector] of projectedBasis(camera).entries()) {
    const label = labels[dimension]
    const visible = vector.length() >= 0.22
    label.style.visibility = visible ? 'visible' : 'hidden'
    if (!visible) continue
    const to = origin.clone().addScaledVector(vector, 33)
    const angle = Math.atan2(vector.y, vector.x)
    strokeSegments(context, [{ from: origin, to }], AXIS_COLORS[dimension], 1.8)
    context.fillStyle = AXIS_COLORS[dimension]
    context.beginPath()
    context.moveTo(to.x, to.y)
    context.lineTo(to.x - 8 * Math.cos(angle - 0.45), to.y - 8 * Math.sin(angle - 0.45))
    context.lineTo(to.x - 8 * Math.cos(angle + 0.45), to.y - 8 * Math.sin(angle + 0.45))
    context.fill()
    label.style.left = `${Math.min(width - 10, to.x + 11 * Math.cos(angle))}px`
    label.style.top = `${to.y + 11 * Math.sin(angle)}px`
  }
}

function scaleForResult(source: Surfaces[], camera: OrthographicCamera, width: number, height: number) {
  const right = new Vector3().setFromMatrixColumn(camera.matrixWorld, 0)
  const up = new Vector3().setFromMatrixColumn(camera.matrixWorld, 1)
  const point = new Vector3()
  let left = Infinity, rightEdge = -Infinity, top = -Infinity, bottom = Infinity
  for (const surfaces of source) {
    for (const side of SURFACES) {
      const { positions } = surfaces[side]
      for (let index = 0; index < positions.length; index += 3) {
        point.fromArray(positions, index)
        const horizontal = point.dot(right)
        const vertical = point.dot(up)
        left = Math.min(left, horizontal)
        rightEdge = Math.max(rightEdge, horizontal)
        top = Math.max(top, vertical)
        bottom = Math.min(bottom, vertical)
      }
    }
  }
  return Math.min(0.82 * width / Math.max(rightEdge - left, Number.EPSILON), 0.84 * height / Math.max(top - bottom, Number.EPSILON))
}

function createResultViewport(canvas: HTMLCanvasElement, container: HTMLElement, initial: ViewportProps) {
  const world = createSurfaceScene()
  const context = contextFor(canvas)
  const triadLabels = container.querySelectorAll<HTMLSpanElement>('.triad-axis-label')
  const source = initial.target ? [initial.surfaces, initial.target] : [initial.surfaces]
  const bounds = meshBounds(source)
  const center = bounds.getCenter(new Vector3())
  const camera = cameraFor(center, directionFromView(initial.view), spanOf(bounds))
  const controls = initial.interactive ? new OrbitControls(camera, canvas) : undefined
  if (controls) {
    controls.target.copy(center)
    controls.minZoom = 0.5
    controls.maxZoom = 3
    controls.enablePan = false
    controls.update()
    controls.saveState()
  }
  let props = initial
  let outlines = targetOutlinesFor(initial.target, initial.mode)
  let width = 1
  let height = 1
  let pixelRatio = 1

  function draw() {
    context.fillStyle = props.dark ? '#181d27' : '#f7f8fc'
    context.fillRect(0, 0, width, height)
    if (props.showRegistered !== false) {
      world.draw(props.surfaces, props.view, props.mode, camera, true)
      context.drawImage(world.renderer.domElement, 0, 0, width, height)
    }
    for (const { surface, project } of outlines) {
      drawTargetOutline(context, project(camera, width, height), surface, props.dark ?? false)
    }
    drawTriad(context, camera, width, height, triadLabels)
  }

  function resize() {
    const box = container.getBoundingClientRect()
    width = Math.max(1, Math.round(box.width))
    height = Math.max(1, Math.round(box.height))
    pixelRatio = Math.min(window.devicePixelRatio || 1, 2)
    canvas.width = Math.round(width * pixelRatio)
    canvas.height = Math.round(height * pixelRatio)
    context.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0)
    world.renderer.setPixelRatio(pixelRatio)
    world.renderer.setSize(width, height, false)
    const fitCamera = cameraFor(center, directionFromView(initial.view), spanOf(bounds))
    setProjection(camera, width, height, scaleForResult(source, fitCamera, width, height), new Vector2(width / 2, height / 2))
    draw()
  }

  function keydown(event: KeyboardEvent) {
    if (!controls) return
    const distance = camera.position.clone().sub(controls.target)
    const upward = new Vector3(0, 0, 1)
    const sideways = new Vector3().crossVectors(upward, distance).normalize()
    const angle = Math.PI / 18
    switch (event.key) {
      case 'ArrowLeft': distance.applyAxisAngle(upward, -angle); break
      case 'ArrowRight': distance.applyAxisAngle(upward, angle); break
      case 'ArrowUp': distance.applyAxisAngle(sideways, -angle); break
      case 'ArrowDown': distance.applyAxisAngle(sideways, angle); break
      case '+':
      case '=': camera.zoom = Math.min(controls.maxZoom, camera.zoom * 1.13); break
      case '-': camera.zoom = Math.max(controls.minZoom, camera.zoom / 1.13); break
      case 'Home': controls.reset(); event.preventDefault(); return
      default: return
    }
    event.preventDefault()
    camera.position.copy(controls.target).add(distance)
    camera.updateProjectionMatrix()
    controls.update()
    draw()
  }

  resize()
  const observer = new ResizeObserver(resize)
  observer.observe(container)
  controls?.addEventListener('change', draw)
  canvas.addEventListener('keydown', keydown)
  return {
    update(next: ViewportProps) {
      if (props.target !== next.target || props.mode !== next.mode) {
        outlines = targetOutlinesFor(next.target, next.mode)
      }
      props = next
      draw()
    },
    dispose() {
      observer.disconnect()
      controls?.dispose()
      canvas.removeEventListener('keydown', keydown)
      world.dispose()
    },
  }
}

const surfaceNames = { endo: 'Endocardium', epi: 'Epicardium', whole: 'Whole LV' } as const

export function MeshViewport(props: ViewportProps) {
  const { surfaces, view, mode, time, target, interactive, boundsSource } = props
  const result = Boolean(target || interactive)
  const container = useRef<HTMLDivElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const resultViewport = useRef<ReturnType<typeof createResultViewport> | null>(null)
  const [previewLayout, setPreviewLayout] = useState<PlotLayout | null>(null)
  const latestProps = useRef(props)
  latestProps.current = props
  const [error, setError] = useState('')

  useLayoutEffect(() => {
    const frame = canvas.current
    const element = container.current
    if (!frame || !element) return
    let active = true
    let preview: ReturnType<typeof createStaticPreview> | undefined
    void loadPlotFonts().then(() => {
      if (!active) return
      try {
        const current = latestProps.current
        if (result) {
          resultViewport.current = createResultViewport(frame, element, current)
        } else {
          preview = createStaticPreview(frame, element, current)
          setPreviewLayout(preview.layout)
        }
        setError('')
      } catch {
        setError('The browser could not open the 3D viewport.')
      }
    })
    return () => {
      active = false
      resultViewport.current?.dispose()
      resultViewport.current = null
      preview?.dispose()
    }
  }, [result, interactive, mode, boundsSource, surfaces, view.azimuth, view.elevation, view.titleSize,
    view.tickSize, view.axisSize, view.endoColor, view.epiColor, view.endoOpacity, view.epiOpacity, view.unit])

  useLayoutEffect(() => {
    resultViewport.current?.update(latestProps.current)
  }, [surfaces, time, target, props.dark, props.showRegistered])

  const surfaceLabel = mode === 'whole' ? 'surfaces' : 'surface'
  const outlineLabel = `target ${mode === 'whole' ? 'outlines' : 'outline'}`
  const comparisonLabel = target
    ? `${surfaceNames[mode]} ${props.showRegistered === false ? outlineLabel : `registered ${surfaceLabel} with ${outlineLabel}`}`
    : `${surfaceNames[mode]} reference ${surfaceLabel}`
  const alternative = result
    ? `${comparisonLabel}${interactive ? '. Drag or use the arrow keys to rotate, and use plus or minus to zoom.' : ''}`
    : `${surfaceNames[mode]} reference preview at t = 0.000; orthographic x, y and z axes`
  return (
    <div
      className={`mesh-viewport ${result ? 'result-viewport' : 'plot-viewport'}`}
      ref={container}
      style={{ width: '100%', height: '100%', minHeight: 0, position: 'relative', background: result ? undefined : PLOT_BACKGROUND }}
    >
      {!result && previewLayout && <PreviewAxes layout={previewLayout} titleSize={view.titleSize} axisSize={view.axisSize} />}
      <canvas
        ref={canvas}
        role="img"
        aria-label={alternative}
        tabIndex={interactive ? 0 : undefined}
        data-testid="mesh-viewport"
        data-scene={result ? 'registration-results' : 'motion-plot'}
        data-mode={mode}
        data-time={result ? time.toFixed(3) : '0.000'}
        data-reference-time={result ? undefined : time.toFixed(3)}
        style={{ position: 'relative', display: 'block', width: '100%', height: '100%', objectFit: 'contain', cursor: interactive ? 'grab' : undefined }}
      />
      {result && AXES.map(axis => <span key={axis} className="triad-axis-label" aria-hidden="true">
        <InlineMath tex={axis.toUpperCase()} />
      </span>)}
      {error && (
        <div role="status" style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center', color: '#30394d' }}>
          {error}
        </div>
      )}
    </div>
  )
}

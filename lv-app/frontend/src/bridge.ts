import type { SolverUpdate } from './run'

interface NativeBridge {
  request(id: string, route: string, body: string): void
  response: { connect(fn: (id: string, result: string) => void): void }
  solverProgress?: { connect(fn: (json: string) => void): void }
}
declare global {
  interface Window {
    qt?: { webChannelTransport: unknown }
    QWebChannel?: new (transport: unknown, connect: (channel: { objects: { desktop: NativeBridge } }) => void) => unknown
  }
}

let connection: Promise<NativeBridge> | undefined
let latestSolver: SolverUpdate | undefined
const solverListeners = new Set<(update: SolverUpdate) => void>()
const pending = new Map<string, { resolve: (value: unknown) => void; reject: (reason: Error) => void }>()
let sequence = 0
function connect() {
  return connection ??= new Promise((resolve, reject) => {
    if (!window.qt || !window.QWebChannel) { reject(new Error('Start LV Motion using the desktop launcher.')); return }
    new window.QWebChannel(window.qt.webChannelTransport, ({ objects }) => {
      objects.desktop.solverProgress?.connect(json => {
        const update: SolverUpdate = JSON.parse(json)
        if (latestSolver?.id === update.id && update.solverSequence <= latestSolver.solverSequence) return
        latestSolver = update
        for (const listener of solverListeners) listener(update)
      })
      objects.desktop.response.connect((id, json) => {
        const task = pending.get(id)
        if (!task) return
        pending.delete(id)
        try {
          const result = JSON.parse(json)
          if (result.error) throw new Error(result.error)
          task.resolve(result.value)
        } catch (error) { task.reject(error as Error) }
      })
      resolve(objects.desktop)
    })
  })
}
export function watchSolver(job: string, render: (update: SolverUpdate) => void) {
  let pending: SolverUpdate | undefined
  let frame: number | undefined
  function receive(update: SolverUpdate) {
    if (update.id !== job || (pending && update.solverSequence <= pending.solverSequence)) return
    pending = update
    if (frame === undefined) frame = requestAnimationFrame(() => {
      frame = undefined
      render(pending!)
    })
  }
  solverListeners.add(receive)
  if (latestSolver) receive(latestSolver)
  return () => {
    solverListeners.delete(receive)
    if (frame !== undefined) cancelAnimationFrame(frame)
  }
}
export async function api<T>(route: string, body: unknown = {}): Promise<T> {
  const bridge = await connect()
  const id = String(++sequence)
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve: value => resolve(value as T), reject })
    bridge.request(id, route, JSON.stringify(body))
  })
}
export async function meshResource(route: string, params: Record<string, string>) {
  const response = await fetch('data/' + route + '?' + new URLSearchParams(params))
  if (!response.ok) throw new Error((await response.json()).error)
  const bytes = await response.arrayBuffer()
  const [pointCount, indexCount] = new Uint32Array(bytes, 0, 2)
  return {
    positions: Array.from(new Float64Array(bytes, 8, pointCount)),
    indices: Array.from(new Uint32Array(bytes, 8 + 8 * pointCount, indexCount)),
  }
}

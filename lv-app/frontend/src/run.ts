import type { MeshInput, Pair } from './pairing'
import { meshFileLocation } from './pairing'
import { meshResource } from './bridge'
import type { ComputeSettings, IntersectionSettings, Interpolation, Metric, Output, Parameters } from './model'
import type { Surfaces } from './scene'
export { api } from './bridge'

export type LogEntry = { elapsed: number; level: 'Info' | 'Warning' | 'Error'; text: string }
export type Stage = 'validate' | 'search' | 'register' | 'reconstruct' | 'export'
export type RunState = 'running' | 'completed' | 'partial' | 'failed' | 'cancelled'
export type RunFailure = {kind: 'no-valid-trials'; reason: 'time-limit' | 'trial-limit' | 'stagnated'; count?: number}
  | {kind: 'geometry-exhausted'; candidateCount: number}
export type GeometryFailure = {stage: 'reference' | 'registration' | 'interpolation'; phase?: number}
export type RunTiming = { totalSeconds: number; stageSeconds: Partial<Record<Stage, number>> }
export type SolverProgress = { trial?: number; phase?: number; iteration?: number; iterationLimit?: number; objective?: number | null; message?: string }
export type MotionProgressStep = {kind: 'building' | 'checking' | 'rechecking' | 'measuring'}
  | {kind: 'locating'; frame: number}
  | {kind: 'repairing'; firstFrame: number; lastFrame: number}
export type Progress = { id: string; state: RunState; stage: Stage; completed: number; total: number; unit: string; detail?: string; motionStep?: MotionProgressStep | null; elapsed: number; log: LogEntry[]; error?: string; failure?: RunFailure; geometryFailure?: GeometryFailure; timing: RunTiming; retryable?: boolean; artifacts?: {path:string|null; files:string[]; failed:Record<string,string>}; search?:{trial:number;score:number}|null; solver?: SolverProgress | null; solverSequence?: number }
export type SolverUpdate = Pick<Progress, 'id' | 'stage' | 'completed' | 'total' | 'unit' | 'detail' | 'motionStep'> & {
  solver: SolverProgress | null; solverSequence: number
}
export type RunRequest = { folder: MeshInput; pairs: Pair[]; reference: number; parameters: Parameters; compute: ComputeSettings; intersection: IntersectionSettings; interpolation: Interpolation; output: Output; unit: string; fingerprint: string; space: string | null; warnings: string[] }
export type RunResult = {
  id: string; state: RunState; retryable?: boolean; metrics: Metric[]; timing: RunTiming
  geometryChecks?: {phase: number; self_intersections: number; inter_surface_intersections: number;
    degenerate_triangles: number; unexpected_boundary_edges: number}[]
  appliedParameters: Parameters['manual']; search: { trial: number; score: number } | null
  log: LogEntry[]; artifacts: { path: string; files: string[]; failed: Record<string, string> } | null
}

export const timingLabels = [
  ['validate', 'Mesh Validation'], ['search', 'TPE Search'], ['register', 'LDDMM Registration'],
  ['reconstruct', 'Motion Interpolation'], ['export', 'Export'],
] as const satisfies readonly [Stage, string][]

export async function loadPair(folder: MeshInput, pair: Pair): Promise<Surfaces> {
  async function load(file: string) {
    const { token, name } = meshFileLocation(folder, file)
    return meshResource('mesh', {token, name})
  }
  const [endo, epi] = await Promise.all([load(pair.endo), load(pair.epi)])
  return {endo, epi}
}
export async function loadRunPair(id: string, i: number, kind: string): Promise<Surfaces> {
  const index = String(i)
  const [endo, epi] = await Promise.all(['endo','epi'].map(surface => meshResource('run/mesh', {id,index,kind,surface})))
  return {endo, epi}
}

export function clock(seconds: number) {
  const rounded = Math.floor(seconds)
  return [Math.floor(rounded / 3600), Math.floor(rounded / 60) % 60, rounded % 60].map(v => String(v).padStart(2, '0')).join(':')
}

export function formatDuration(seconds: number | undefined) {
  if (seconds === undefined) return 'N/A'
  if (seconds < 60) return `${seconds.toFixed(2)} s`
  if (seconds === 60) return '1 min'
  if (seconds === 3600) return '1 h'

  const wholeSeconds = Math.floor(seconds)
  const minutes = Math.floor(wholeSeconds / 60)
  const remainingSeconds = wholeSeconds % 60
  if (seconds < 3600) return `${minutes} min ${remainingSeconds} s`

  return `${Math.floor(minutes / 60)} h ${minutes % 60} min ${remainingSeconds} s`
}


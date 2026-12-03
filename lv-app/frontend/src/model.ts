import type { SurfaceMode, ViewSettings } from './scene'
import { formatContinuous } from './presentation'

export const parameterKeys = ['sigma_v_over_L', 'sigma_w_over_sigma_v', 'iterations', 'number_of_time_points'] as const
export type ParameterKey = typeof parameterKeys[number]
export const parameterLabels: Record<ParameterKey, {
  title: string; ratio?: ['v' | 'w', 'L' | 'v']; integerMinimum?: number
}> = {
  sigma_v_over_L: { title: 'Deformation Kernel Width', ratio: ['v', 'L'] },
  sigma_w_over_sigma_v: { title: 'Attachment Kernel Width Ratio', ratio: ['w', 'v'] },
  iterations: { title: 'Max Iterations', integerMinimum: 1 },
  number_of_time_points: { title: 'Number of Time Points', integerMinimum: 2 },
}
export function parameterName(key: ParameterKey) {
  const { title, ratio } = parameterLabels[key]
  if (!ratio) return title
  const [numerator, denominator] = ratio
  return `${title} (σ_${numerator}/${denominator === 'L' ? 'L' : 'σ_v'})`
}
export function formatParameterValue(key: ParameterKey, value: number) {
  return parameterLabels[key].integerMinimum === undefined ? formatContinuous(value) : String(value)
}
type SearchBound = 'lower' | 'upper'
type SearchRange = { active: boolean; lower: number; upper: number; orderErrorBound?: SearchBound }
// Constructor defaults for Optuna's TPESampler.
export const recommendedSampler = { startup: 10, candidates: 24 }
export const timeUnitSeconds = { h: 3600, min: 60, s: 1 } as const
export type TimeUnit = keyof typeof timeUnitSeconds
export type Parameters = {
  manual: Record<ParameterKey, number>
  search: Record<ParameterKey, SearchRange>
  sampler: typeof recommendedSampler
  stop: { kind: 'time' | 'trials'; timeSeconds: number; timeUnit: TimeUnit; trials: number }
}
export const defaultParameters: Parameters = {
  manual: { sigma_v_over_L: 0.08, sigma_w_over_sigma_v: 0.50, iterations: 180, number_of_time_points: 11 },
  search: {
    sigma_v_over_L: { active: false, lower: 0.05, upper: 0.15 },
    sigma_w_over_sigma_v: { active: false, lower: 0.30, upper: 0.90 },
    iterations: { active: false, lower: 100, upper: 500 },
    number_of_time_points: { active: false, lower: 10, upper: 50 },
  },
  sampler: recommendedSampler, stop: { kind: 'time', timeSeconds: 3600, timeUnit: 'min', trials: 30 },
}

export type Hardware = {
  gpuAvailable: boolean; gpuName: string; gpuReason: string; physicalCores: number; logicalProcessors: number
}
export type ComputeSettings = { device: 'cpu' | 'gpu'; cpuThreads: number }
export function computeDefaults(hw: Hardware): ComputeSettings {
  return { device: hw.gpuAvailable ? 'gpu' : 'cpu', cpuThreads: hw.physicalCores }
}

export function timeLimitValue({ timeSeconds, timeUnit }: Parameters['stop']) {
  return timeSeconds / timeUnitSeconds[timeUnit]
}
function numberIsValid(value: number, minimum?: number) {
  return Number.isFinite(value) && (minimum === undefined ? value > 0 : Number.isInteger(value) && value >= minimum)
}
function numberRequirement(minimum?: number) {
  return minimum === undefined ? 'a finite number greater than 0' : `a whole number of at least ${minimum}`
}

export function cpuThreadError(value: number, maximum: number) {
  return numberIsValid(value, 1) && value <= maximum ? undefined : `Enter a whole number from 1 to ${maximum}.`
}

export function lddmmParameterError(key: ParameterKey, value: number): string | undefined {
  const { integerMinimum } = parameterLabels[key]
  return numberIsValid(value, integerMinimum) ? undefined : `Enter ${numberRequirement(integerMinimum)}.`
}

export function editSearchBound(key: ParameterKey, row: SearchRange, bound: SearchBound, value: number): SearchRange {
  const edited = { ...row, [bound]: value }
  const { integerMinimum } = parameterLabels[key]
  if (numberIsValid(edited.lower, integerMinimum) && numberIsValid(edited.upper, integerMinimum)) {
    edited.orderErrorBound = edited.lower >= edited.upper ? row.orderErrorBound ?? bound : undefined
  }
  return edited
}

export function searchRangeErrors(key: ParameterKey, row: SearchRange): { lower?: string; upper?: string } {
  if (!row.active) return {}
  const { integerMinimum } = parameterLabels[key]
  const requirement = numberRequirement(integerMinimum)
  const validLower = numberIsValid(row.lower, integerMinimum)
  const validUpper = numberIsValid(row.upper, integerMinimum)
  const orderErrorBound = validLower && validUpper && row.lower >= row.upper
    ? row.orderErrorBound ?? 'lower' : undefined
  const errors: { lower?: string; upper?: string } = {}
  if (!validLower || orderErrorBound === 'lower') {
    errors.lower = validUpper && row.upper === integerMinimum
      ? `The upper limit must exceed ${integerMinimum} to allow a lower limit. Increase the upper limit and enter ${requirement} below it.`
      : `Enter ${requirement}${validUpper ? ` and below ${formatParameterValue(key, row.upper)}` : ''}.`
  }
  if (!validUpper || orderErrorBound === 'upper') {
    const upperRequirement = validLower && integerMinimum !== undefined
      ? `a whole number above ${row.lower}`
      : `${requirement}${validLower ? ` and above ${formatParameterValue(key, row.lower)}` : ''}`
    errors.upper = `Enter ${upperRequirement}.`
  }
  return errors
}

export function samplerParameterError(key: keyof Parameters['sampler'], value: number) {
  const minimum = key === 'startup' ? 0 : 1
  return numberIsValid(value, minimum) ? undefined : `Enter ${numberRequirement(minimum)}.`
}

export function stopLimitError(stop: Parameters['stop']) {
  if (stop.kind === 'trials') {
    return numberIsValid(stop.trials, 1) ? undefined : 'Enter a whole number of at least 1 trial.'
  }
  return numberIsValid(stop.timeSeconds) && numberIsValid(timeLimitValue(stop))
    ? undefined : `Enter a finite time limit greater than 0 ${stop.timeUnit}.`
}

export function hasSearchParameters(params: Parameters): boolean {
  return parameterKeys.some(key => params.search[key].active)
}

export function parametersValid(params: Parameters): boolean {
  const valuesValid = parameterKeys.every(key => {
    const row = params.search[key]
    if (!row.active) return !lddmmParameterError(key, params.manual[key])
    const { lower, upper } = searchRangeErrors(key, row)
    return !lower && !upper
  })
  return valuesValid && (!hasSearchParameters(params) || (!stopLimitError(params.stop) &&
    !samplerParameterError('startup', params.sampler.startup) && !samplerParameterError('candidates', params.sampler.candidates)))
}

export const modes: SurfaceMode[] = ['endo', 'epi', 'whole']
export const surfaceNames = { endo: 'Endocardium', epi: 'Epicardium', whole: 'Whole LV' }
export const namesOnDisk = { endo: 'endocardial_surface_motion', epi: 'epicardial_surface_motion', whole: 'whole_lv_motion' }
export const metricsName = 'surface_distance_metrics.csv'
export const logName = 'run_log.txt'
export const motionName = 'reconstructed_motion.npz'
export const registeredPhaseName = 'registered_phase_data.npz'
export function motionArchive(enabled: boolean) {
  return enabled ? {name: motionName, label: 'Reconstructed motion data'}
    : {name: registeredPhaseName, label: 'Registered phase data'}
}
export type IntersectionSettings = { tightInclusion: boolean; ipc: boolean }
export const defaultIntersection: IntersectionSettings = { tightInclusion: true, ipc: true }

export const interpolationMethods = {
  periodic_pchip: 'Periodic PCHIP',
  periodic_cubic_spline: 'Periodic Cubic Spline',
} as const
export type Interpolation = { enabled: boolean; method: keyof typeof interpolationMethods; samplesPerCycle: number }
export const defaultInterpolation: Interpolation = { enabled: true, method: 'periodic_pchip', samplesPerCycle: 300 }
export function interpolationValid({ enabled, method, samplesPerCycle }: Interpolation) {
  return enabled === false || (Object.hasOwn(interpolationMethods, method) && Number.isSafeInteger(samplesPerCycle) && samplesPerCycle >= 2)
}
type VideoSetting = { enabled: boolean; format: 'mp4' | 'avi' }
export type Destination = { token: string; label: string }
export type Output = ViewSettings & {
  duration: number; fps: number; videos: Record<SurfaceMode, VideoSetting>
  quality: boolean; log: boolean; motion: boolean; folder: Destination | null
}
const defaultVideoSettings = {
  azimuth: 45, elevation: 35, titleSize: 42, tickSize: 34, axisSize: 40,
  endoColor: '#8CBFF2', epiColor: '#F29499', endoOpacity: 30, epiOpacity: 40,
  duration: 10, fps: 30,
}
export const defaultOutput: Output = {
  ...defaultVideoSettings, quality: true, log: true, motion: true, folder: null,
  videos: { endo: { enabled: true, format: 'mp4' }, epi: { enabled: true, format: 'mp4' }, whole: { enabled: true, format: 'mp4' } },
}
export function resetFileSelection(output: Output, enabled: boolean): Output {
  const videos = {...output.videos}
  for (const surface of modes) videos[surface] = {...videos[surface], enabled}
  return {...output, motion: true, quality: true, log: true, videos}
}
export function resetVideoSettings(output: Output): Output {
  return { ...output, ...defaultVideoSettings }
}
export function selectedOutputs(output: Output, interpolationEnabled = true) {
  const archive = motionArchive(interpolationEnabled)
  return [
    ...modes.filter(surface => interpolationEnabled && output.videos[surface].enabled).map(surface => ({
      name: videoFilename(surface, output),
      label: `${surfaceNames[surface]} video (${(output.videos[surface].format ?? 'mp4').toUpperCase()})`,
    })),
    ...(output.motion ? [{...archive, label: `${archive.label} (NPZ)`}] : []),
    ...(output.quality ? [{name: metricsName, label: 'Quality report (CSV)'}] : []),
    ...(output.log ? [{name: logName, label: 'Run log (TXT)'}] : []),
  ]
}
export function outputFiles(output: Output, interpolationEnabled = true) {
  return selectedOutputs(output, interpolationEnabled).map(file => file.name)
}
export function videoFilename(surface: SurfaceMode, output: Output) {
  return `${namesOnDisk[surface]}.${output.videos[surface].format}`
}

export const directions = ['registered_to_target', 'target_to_registered'] as const
export type Direction = typeof directions[number]
export const directionLabels = { registered_to_target: 'Registered → Target', target_to_registered: 'Target → Registered' }
export type Surface = 'endo' | 'epi'
export const surfacesToMeasure: Surface[] = ['endo', 'epi']
export type Metric = {
  phase: number; t: number; surface: Surface; direction: Direction; n_samples: number
  asd: number; rms: number; p95: number; max_sampled_distance: number
}
export function filterMetrics(rows: Metric[], phase: number | 'all', surface: Surface | 'both', direction: Direction | 'both') {
  return rows.filter(row => (phase === 'all' || row.phase === phase) && (surface === 'both' || row.surface === surface) &&
    (direction === 'both' || row.direction === direction))
}

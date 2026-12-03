import { Fragment, useEffect, useLayoutEffect, useRef, useState, type PointerEvent, type RefObject } from 'react'
import { ArrowLeft, Check, Circle, ClipboardList, FileText } from 'lucide-react'
import { HelpTooltip } from './help'
import { InlineMath } from './math'
import { formatContinuous } from './presentation'
import { directionLabels, directions, filterMetrics, formatParameterValue, hasSearchParameters, outputFiles, parameterKeys, surfaceNames, surfacesToMeasure, type Direction, type Metric, type Surface } from './model'
import { clock, formatDuration, loadRunPair, timingLabels, type LogEntry, type Progress, type RunFailure, type RunRequest, type RunResult, type RunTiming, type SolverUpdate, type Stage } from './run'
import { watchSolver } from './bridge'
import { MeshViewport, targetOutlineColor, type SurfaceMode, type Surfaces } from './scene'
import { Footer, LddmmParameterLabel } from './settings'
import { PageBody, PageHeader } from './shell'

const stageNames: Record<Stage, [string, string]> = {
  validate: ['Validate input meshes', 'Validating Meshes'], search: ['Search LDDMM parameters', 'Search LDDMM parameters'],
  register: ['Register target phases', 'Registering Meshes'], reconstruct: ['Interpolate motion', 'Preparing Motion'],
  export: ['Export selected files', 'Exporting Selected Files'],
}

const progressDecimal = new Intl.NumberFormat('en-US', {useGrouping:false, minimumFractionDigits:3, maximumFractionDigits:3})

function ProgressMetric({label, value}: {label: string; value?: string | number | null}) {
  return <div><dt>{label}</dt><dd>{value ?? '—'}</dd></div>
}

function ProgressDetails({progress}: {progress: Progress}) {
  const {stage, solver, search} = progress
  const searching = stage === 'search'
  const fitting = searching || stage === 'register'
  if (!fitting) {
    return <div className="progress-details"><span>Elapsed: {clock(progress.elapsed)}</span>{stage !== 'reconstruct' && progress.detail && <span>{progress.detail}</span>}</div>
  }
  const hasBestGroup = searching || Boolean(search)
  return (
    <div className={`progress-metrics${hasBestGroup ? ' with-search' : ''}`}>
      <dl className="current-metrics" aria-label="Current fit">
        <ProgressMetric label="Elapsed" value={clock(progress.elapsed)} />
        {searching && <ProgressMetric label="Trial" value={solver?.trial} />}
        <ProgressMetric label="Phase" value={solver?.phase} />
        <ProgressMetric label="Iteration" value={solver?.iteration != null && solver.iterationLimit != null ? `${solver.iteration}/${solver.iterationLimit}` : undefined} />
        <ProgressMetric label="Objective" value={solver?.objective != null && Number.isFinite(solver.objective) ? progressDecimal.format(solver.objective) : undefined} />
      </dl>
      {hasBestGroup && <dl className="best-metrics" aria-label="Best search result">
        <ProgressMetric label="Best trial" value={search?.trial} />
        <ProgressMetric label="Score" value={search && Number.isFinite(search.score) ? progressDecimal.format(search.score) : undefined} />
      </dl>}
    </div>
  )
}

function useSolverProgress(polled: Progress, enabled: boolean): Progress {
  const [sample, setSample] = useState<SolverUpdate | null>(null)
  useEffect(() => {
    if (enabled) return watchSolver(polled.id, setSample)
  }, [polled.id, enabled])
  if (!enabled || !sample || sample.id !== polled.id || sample.solverSequence <= (polled.solverSequence ?? 0)) return polled
  // The status poll owns the clock and log. Transitions also carry their own
  // snapshot, so a new motion step cannot inherit an earlier step's counts.
  return sample.stage === polled.stage && sample.stage !== 'reconstruct'
    ? {...polled, solver: sample.solver} : {...polled, ...sample}
}

function motionProgressLabel(step: Progress['motionStep'], total: number): string {
  switch (step?.kind) {
    case 'checking': return 'Checking motion frames'
    case 'rechecking': return 'Rechecking motion frames after repair'
    case 'measuring': return 'Measuring registration quality'
    case 'locating': return `Locating contact near frame ${step.frame} of ${total}`
    case 'repairing': {
      const {firstFrame, lastFrame} = step
      if (firstFrame === lastFrame) return `Repairing motion frame ${firstFrame} of ${total}`
      const range = firstFrame < lastFrame ? `${firstFrame}–${lastFrame}`
        : `${firstFrame === total ? total : `${firstFrame}–${total}`} and ${lastFrame === 1 ? '1' : `1–${lastFrame}`}`
      return `Repairing motion frames ${range} of ${total}`
    }
    default: return 'Building motion interpolation'
  }
}

export function RunProgress({progress: polled, config, viewLog, cancel}: {
  progress: Progress; config: RunRequest; viewLog: () => void; cancel: () => Promise<boolean>
}) {
  const [cancelMode, setCancelMode] = useState<'idle' | 'confirm' | 'requested'>('idle')
  const cancelRequested = useRef(false)
  const running = polled.state === 'running'
  const live = useSolverProgress(polled, running && cancelMode !== 'requested')
  const progress = cancelMode === 'requested' ? {...polled, solver: null} : live
  async function confirmCancellation() {
    if (!running || cancelRequested.current) return
    cancelRequested.current = true
    setCancelMode('requested')
    if (!await cancel()) {
      cancelRequested.current = false
      setCancelMode('idle')
    }
  }
  const stages = (Object.keys(stageNames) as Stage[]).filter(stage => stage !== 'search' || hasSearchParameters(config.parameters))
    .filter(stage => stage !== 'reconstruct' || config.interpolation?.enabled !== false)
    .filter(stage => stage !== 'export' || outputFiles(config.output, config.interpolation?.enabled).length)
  const active = stages.indexOf(progress.stage)
  const motion = progress.stage === 'reconstruct'
  const step = progress.motionStep
  const determinate = !motion || step?.kind === 'checking' || step?.kind === 'rechecking' || step?.kind === 'measuring'
  const label = motion ? motionProgressLabel(step, progress.total) : stageNames[progress.stage][1]
  const unit = motion && step?.kind === 'measuring' ? (progress.total === 1 ? 'target phase' : 'target phases') : progress.unit
  const percent = Math.round(100 * progress.completed / Math.max(progress.total, 1))
  const timedSearch = progress.stage === 'search' && progress.unit === 's'
  return <main className="wizard-page">
    <PageHeader title="Run Progress" />
    <PageBody className="progress-page">
      <h2>{stageNames[progress.stage][1]}</h2>
      {motion && <p className="motion-progress-step" role="status">{label}</p>}
      {determinate && <div className="section-heading">
        <span>{timedSearch ? <>
          <span className="search-seconds">{progress.completed}</span>
          <span>{` of ${progress.total} s complete`}</span>
        </> : <>{progress.completed} of {progress.total} {unit} complete</>}</span>
        <span>{percent}<InlineMath tex="\%" /></span>
      </div>}
      <progress aria-label={label} value={determinate ? progress.completed : undefined} max={determinate ? progress.total : undefined} />
      <ProgressDetails progress={progress} />
      <section className="run-stages"><h2>Stages</h2>
        {stages.map((stage,index) => <div className="stage-row" key={stage}>
          {index < active ? <Check className="ok-icon" /> : <Circle className={index === active ? 'active-icon' : 'pending-icon'} />}
          <span>{stageNames[stage][0]}</span><span>{index < active ? 'Complete' : index === active ? 'In progress' : 'Pending'}</span>
        </div>)}
      </section>
    </PageBody>
    <Footer><button onClick={viewLog}>View Log</button><button disabled={!running || cancelMode === 'requested'} onClick={() => setCancelMode('confirm')}>Stop Run</button></Footer>
    {running && cancelMode === 'confirm' && <CancelRunDialog dismiss={() => setCancelMode('idle')} confirm={confirmCancellation} />}
  </main>
}

function CancelRunDialog({dismiss, confirm}: {dismiss: () => void; confirm: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])
  function keepRunning() {
    dialog.current?.close()
    dismiss()
  }
  return <dialog className="log-dialog cancel-run-dialog app-scroll" ref={dialog}
    aria-labelledby="cancel-run-title" aria-describedby="cancel-run-description"
    onCancel={event => {event.preventDefault();keepRunning()}}
    onClick={event => {if (event.target === event.currentTarget) keepRunning()}}>
    <div className="cancel-run-body">
      <h2 id="cancel-run-title">Run in progress</h2>
      <p id="cancel-run-description">Stopping now may leave incomplete results.</p>
      <div className="actions">
        <button className="primary" autoFocus onClick={keepRunning}>Keep Running</button>
        <button onClick={confirm}>Stop Run</button>
      </div>
    </div>
  </dialog>
}

function LogScrollbar({ viewport }: { viewport: RefObject<HTMLDivElement | null> }) {
  const [thumb, setThumb] = useState<{ track: number; height: number; top: number } | null>(null)
  const drag = useRef({ y: 0, scrollTop: 0 })
  useEffect(() => {
    const element = viewport.current
    const table = element?.querySelector('table')
    if (!element || !table) return
    const update = () => {
      const {clientHeight: track, scrollHeight, scrollTop} = element
      const range = scrollHeight - track
      if (!range || !track) { setThumb(null); return }
      const height = Math.min(track, Math.max(24, track * track / scrollHeight))
      setThumb({track, height, top: (track - height) * scrollTop / range})
    }
    const observer = new ResizeObserver(update)
    observer.observe(element)
    observer.observe(table)
    element.addEventListener('scroll', update)
    update()
    return () => {
      observer.disconnect()
      element.removeEventListener('scroll', update)
    }
  }, [viewport])
  if (!thumb) return null

  function start(event: PointerEvent<HTMLDivElement>) {
    const element = viewport.current
    if (!event.isPrimary || event.button !== 0 || !thumb || !element) return
    const track = event.currentTarget
    const offset = event.clientY - track.getBoundingClientRect().top
    if (offset < thumb.top || offset >= thumb.top + thumb.height) {
      if (event.pointerType !== 'touch') {
        event.preventDefault()
        element.scrollTop += (offset < thumb.top ? -1 : 1) * element.clientHeight
      }
      return
    }
    if (thumb.height >= thumb.track) return
    event.preventDefault()
    drag.current = {y: event.clientY, scrollTop: element.scrollTop}
    track.setPointerCapture(event.pointerId)
    track.dataset.dragging = ''
  }

  function move(event: PointerEvent<HTMLDivElement>) {
    const element = viewport.current
    const track = event.currentTarget
    if (!event.isPrimary || !element || !thumb || thumb.height >= thumb.track ||
      !('dragging' in track.dataset) || !track.hasPointerCapture(event.pointerId)) return
    const ratio = (element.scrollHeight - element.clientHeight) / (thumb.track - thumb.height)
    element.scrollTop = drag.current.scrollTop + (event.clientY - drag.current.y) * ratio
  }

  return <div className="log-scrollbar-anchor" aria-hidden="true">
    <div className="log-scrollbar" style={{height: thumb.track}} onPointerDown={start} onPointerMove={move}
      onLostPointerCapture={event => { if (event.isPrimary) delete event.currentTarget.dataset.dragging }}>
      <div className="log-scrollbar-thumb" style={{height: thumb.height, top: thumb.top}} />
    </div>
  </div>
}

export function RunLog({ rows, close }: { rows: LogEntry[]; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const events = useRef<HTMLDivElement>(null)
  const followLatest = useRef(true)
  useLayoutEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])
  useLayoutEffect(() => {
    const viewport = events.current
    if (followLatest.current && viewport) viewport.scrollTop = viewport.scrollHeight
  }, [rows.length])
  return <dialog className="log-dialog run-log-dialog app-scroll" ref={dialog} aria-labelledby="log-title" onCancel={event => { event.preventDefault(); close() }}>
    <div className="section-heading"><h2 id="log-title">Run Log</h2></div>
    <div className="table-frame log-table app-scroll" ref={events} role="region" aria-label="Log events" tabIndex={0}
      onScroll={({currentTarget}) => {
        const {scrollHeight, clientHeight, scrollTop} = currentTarget
        followLatest.current = scrollHeight - clientHeight - scrollTop <= 1
      }}>
      <LogScrollbar viewport={events} />
      <table className="data-table"><thead><tr><th>Elapsed</th><th>Level</th><th>Event</th></tr></thead>
        <tbody>{rows.map((row,i) => <tr key={i}><td>{clock(row.elapsed)}</td><td className={row.level === 'Info' ? '' : row.level === 'Warning' ? 'warning-text' : 'field-error'}>{row.level}</td><td>{row.text}</td></tr>)}</tbody>
      </table>
    </div>
    <div className="actions"><button onClick={close} autoFocus>Close</button></div>
  </dialog>
}

const distanceUnitSuffix = (unit: string) => unit === 'raw coordinate units' ? '' : ` (${unit})`
function AppliedParameterValues({ values }: { values: RunResult['appliedParameters'] }) {
  return <dl className="applied-parameter-values">
    {parameterKeys.map(key => <div key={key}><dt><LddmmParameterLabel parameter={key} /></dt><dd>{formatParameterValue(key, values[key])}</dd></div>)}
  </dl>
}

const comparisonMetrics = [
  {
    key: 'asd', label: 'ASD', name: 'Average Surface Distance',
    explanation: 'Mean of the two directional averages of nearest-point distances between the registered and target surfaces.',
    directional: 'Mean nearest-point distance from sampled points on the source surface to the destination surface.',
  },
  {
    key: 'rms', label: 'RMS', name: 'Root Mean Square Surface Distance',
    explanation: 'Mean of the two directional root mean square nearest-point distances. Squaring gives larger distances greater weight within each direction.',
    directional: 'Square root of the mean squared nearest-point distances in the displayed direction. Larger distances contribute more to this measure.',
  },
  {
    key: 'p95', label: 'P95', name: '95th Percentile Surface Distance',
    explanation: 'Mean of the two directional 95th percentiles of nearest-point distances. Each percentile summarizes the upper tail of its directional distance distribution.',
    directional: '95th percentile of the nearest-point distances in the displayed direction. This statistic summarizes the upper tail of the distance distribution.',
  },
] as const

function MetricHeaders({ directional = false }: { directional?: boolean }) {
  return comparisonMetrics.map(metric => <th key={metric.key} scope="col">
    <HelpTooltip label={metric.label}>
      <strong>{metric.name}</strong><br />{directional ? metric.directional : metric.explanation}
    </HelpTooltip>
  </th>)
}

function SurfaceMetricsTable({ rows, surfaces, caption }: {
  rows: Metric[]; surfaces: readonly Surface[]; caption?: string
}) {
  return <table className="data-table compact surface-metrics">
    {caption && <caption>{caption}</caption>}
    <thead><tr><th scope="col">Surface</th><MetricHeaders /></tr></thead>
    <tbody>
      {surfaces.map(surface => {
        const samples = rows.filter(row => row.surface === surface)
        return <tr key={surface}><th scope="row">{surfaceNames[surface]}</th>
          {comparisonMetrics.map(({ key }) => <td key={key}>
            {samples.length ? formatContinuous(samples.reduce((sum, row) => sum + row[key], 0) / samples.length) : '—'}
          </td>)}
        </tr>
      })}
    </tbody>
  </table>
}

function RunDurations({timing, includeUnusedSearch = false, interpolationEnabled = true}: {
  timing: RunTiming; includeUnusedSearch?: boolean; interpolationEnabled?: boolean
}) {
  return <dl className="run-facts" aria-label="Run durations">
    {timingLabels.map(([stage,label]) => {
      if (stage === 'reconstruct' && !interpolationEnabled) return null
      const seconds = timing.stageSeconds[stage]
      if (seconds === undefined && !(stage === 'search' && includeUnusedSearch)) return null
      return <div key={stage}><dt>{label}</dt><dd>{formatDuration(seconds)}</dd></div>
    })}
    <div><dt>Total</dt><dd>{formatDuration(timing.totalSeconds)}</dd></div>
  </dl>
}

function failedSearchMessage(failure: RunFailure) {
  if (failure.kind === 'geometry-exhausted') {
    return failure.candidateCount === 1 ? 'The single candidate parameter set did not meet the geometric validity criteria.'
      : `None of the ${failure.candidateCount} candidate parameter sets met the geometric validity criteria.`
  }
  switch (failure.reason) {
    case 'time-limit': return 'The search reached its time limit before any trial produced a valid score.'
    case 'trial-limit': return 'The search reached its trial limit before any trial produced a valid score.'
    case 'stagnated': {
      const trials = failure.count === undefined ? 'consecutive trials'
        : failure.count === 1 ? '1 trial' : `${failure.count} consecutive trials`
      return `The search stopped after ${trials} without progress. No trial produced a valid score.`
    }
  }
}

export function FailedRunSummary({failure, progress, viewLog, editSetup}: {
  failure: RunFailure; progress: Progress; viewLog: () => void; editSetup: () => void
}) {
  const noValidTrials = failure.kind === 'no-valid-trials'
  const files = progress.artifacts?.files ?? []
  return <main className="run-summary wizard-page">
    <PageHeader title="Run Summary" detail={<span className="badge failed">Failed</span>} />
    <PageBody>
    <section className="error-box run-failure" role="alert" aria-labelledby="failure-heading">
      <h2 id="failure-heading">{noValidTrials ? 'No valid trials' : 'Geometric validation failed'}</h2>
      <p>{failedSearchMessage(failure)}</p>
      <div className="actions"><button onClick={viewLog}>View Log</button><button className="primary" onClick={editSetup}>Edit Setup</button></div>
    </section>
    <RunDurations timing={progress.timing} />
    <section className="settings-panel failure-files" aria-labelledby="failure-files-heading">
      <h2 className="panel-heading" id="failure-files-heading">Exported Files</h2>
      <div className="settings-body">
        {files.length ? <table className="data-table compact">
          <thead><tr><th scope="col">File</th><th scope="col">Output Folder</th></tr></thead>
          <tbody>{files.map(file => <tr key={file}><th scope="row">{file}</th><td>{progress.artifacts?.path}</td></tr>)}</tbody>
        </table> : <p className="muted">No files exported.</p>}
      </div>
    </section>
    </PageBody>
  </main>
}

export function RunSummary({result, config, phase, setPhase, dark, viewLog, openReport, retry, busy, comparisonOpen, setComparisonOpen}: {
  result: RunResult; config: RunRequest; phase: number; setPhase: (phase: number) => void; dark: boolean
  viewLog: () => void; openReport: () => void; retry: () => void; busy: boolean
  comparisonOpen: boolean; setComparisonOpen: (open: boolean) => void
}) {
  const files = result.artifacts?.files ?? []
  const failures = Object.entries(result.artifacts?.failed ?? {})
  const targetMetrics = result.metrics.filter(row => row.phase !== config.reference)
  const targetPhaseCount = new Set(targetMetrics.map(row => row.phase)).size
  return <main className="run-summary wizard-page">
    <PageHeader title="Run Summary" detail={
      <span className={failures.length ? 'badge' : 'badge success'}>{!failures.length && <Check size={15} aria-hidden="true" />}
        {result.state === 'cancelled' ? 'Export cancelled' : failures.length ? 'Completed with export errors' : 'Completed'}
      </span>
    } />
    <PageBody>
    <RunDurations timing={result.timing} includeUnusedSearch interpolationEnabled={config.interpolation?.enabled} />
    <section className="settings-panel applied-parameters">
      <h2 className="panel-heading">LDDMM Parameters</h2>
      <AppliedParameterValues values={result.appliedParameters} />
    </section>
    <div className="run-summary-grid">
      <section className="settings-panel" aria-labelledby="summary-files">
        <h2 className="panel-heading" id="summary-files">Exported Files</h2>
        <div className="settings-body">
          {result.artifacts?.path && <div className="run-destination"><strong>Output Folder</strong><span>{result.artifacts.path}</span></div>}
          {failures.length > 0 && <div className="error-box" role="alert"><strong>Export errors</strong>
            <ul>{failures.map(([file,reason]) => <li key={file}>{file} · {reason}</li>)}</ul>
            {result.retryable !== false && <button onClick={retry} disabled={busy}>Retry failed exports</button>}</div>}
          {files.length ? <ul className="run-file-list">{files.map(file => <li key={file}><FileText size={16} aria-hidden="true" />{file}</li>)}</ul>
            : <p className="muted">No files exported.</p>}
        </div>
      </section>
      <section className="settings-panel summary-quality-panel" aria-labelledby="summary-quality">
        <h2 className="panel-heading" id="summary-quality">Registration Quality{distanceUnitSuffix(config.unit)}</h2>
        <div className="settings-body summary-quality">
          <SurfaceMetricsTable rows={targetMetrics} surfaces={surfacesToMeasure}
            caption={`Mean values across both directions and ${targetPhaseCount} target ${targetPhaseCount === 1 ? 'phase' : 'phases'}`} />
          <div className="summary-actions">
            <button className="primary" onClick={openReport}><ClipboardList /> Open Quality Report</button>
            <button onClick={viewLog}><FileText /> View Log</button>
          </div>
        </div>
      </section>
    </div>
    <details className="settings-panel run-comparison" open={comparisonOpen}
      onToggle={event => setComparisonOpen(event.currentTarget.open)}>
      <summary className="panel-heading">Registration Visualization</summary>
      {comparisonOpen && <MeshComparison {...{result,config,phase,setPhase,dark}} />}
    </details>
    </PageBody>
  </main>
}

function MeshComparison({result, config, phase, setPhase, dark}: {
  result: RunResult; config: RunRequest; phase: number; setPhase: (phase: number) => void; dark: boolean
}) {
  const [surface,setSurface] = useState<SurfaceMode>('endo')
  const [showRegistered, setShowRegistered] = useState(true)
  const index = config.pairs.findIndex(pair => pair.phase === phase)
  const isReference = phase === config.reference
  const [meshes,setMeshes] = useState<{index:number; registered:Surfaces;target?:Surfaces} | null>(null)
  const [meshError,setMeshError] = useState('')
  useEffect(() => {
    let live = true
    setMeshError('')
    Promise.all([loadRunPair(result.id, index, 'registered'), isReference ? undefined : loadRunPair(result.id,index,'target')])
      .then(([registered,target]) => {if(live) setMeshes({index,registered,target})})
      .catch(e => {if(live) setMeshError(e.message)})
    return () => {live=false}
  },[index,isReference,result.id])
  const target = meshes?.index === index ? meshes.target : undefined
  const showFill = isReference || showRegistered
  const geometry = result.geometryChecks?.find(row => row.phase === phase)
  const stats = filterMetrics(result.metrics, phase, surface === 'whole' ? 'both' : surface, 'both')
  const visibleSurfaces = surface === 'whole' ? surfacesToMeasure : [surface]
  return <div className="settings-body comparison-body">
    <div>
      <div className="comparison-controls">
        <label className="field">Phase <select className="comparison-phase-select" value={phase} onChange={event => setPhase(Number(event.target.value))}>
          {config.pairs.map(pair => <option key={pair.phase} value={pair.phase}>Phase {pair.phase}{pair.phase === config.reference ? ' (Reference)' : ''}</option>)}
        </select></label>
        <label className="field">Surface <select value={surface} onChange={event => setSurface(event.target.value as SurfaceMode)}>
          {(['endo','epi','whole'] as const).map(mode => <option value={mode} key={mode}>{surfaceNames[mode]}</option>)}
        </select></label>
        <label className="field comparison-mesh-toggle">
          <input type="checkbox" role="switch" checked={showFill} disabled={isReference}
            onChange={event => setShowRegistered(event.target.checked)} /> Show registered mesh
        </label>
      </div>
      <div className="comparison-viewport">
        {meshes?.index === index ? <MeshViewport key={index} surfaces={meshes.registered} target={target} time={config.pairs[index].t}
          view={config.output} mode={surface} dark={dark} showRegistered={showFill} interactive /> : <p role="status">{meshError || 'Loading meshes…'}</p>}
      </div>
      <div className="mesh-legend">
        {visibleSurfaces.map(label => {
          const legendName = surface === 'whole' ? surfaceNames[label] : 'Surface'
          return <Fragment key={label}>
            {showFill && <span><i aria-hidden="true" style={{background:config.output[label === 'endo' ? 'endoColor' : 'epiColor']}} /> {isReference ? 'Reference' : 'Registered'} {legendName}</span>}
            {target && <span><i aria-hidden="true" className="outline-key" style={{color:targetOutlineColor(label,dark)}} /> Target {legendName}</span>}
          </Fragment>
        })}
      </div>
    </div>
    <div className="comparison-metrics">
      <h3>Registration Quality{distanceUnitSuffix(config.unit)}</h3>
      {isReference ? <p className="muted">Reference phase. Distances are measured for target phases.</p> : <SurfaceMetricsTable rows={stats} surfaces={visibleSurfaces} />}
      {geometry && <section className="settings-panel comparison-checks">
        <h3 className="panel-heading">Geometry Checks</h3>
        <dl className="settings-body comparison-diagnostics">
          <dt>Self-intersections</dt><dd>{geometry.self_intersections}</dd>
          <dt>Endocardium – epicardium intersections</dt><dd>{geometry.inter_surface_intersections}</dd>
          <dt>Degenerate triangles</dt><dd>{geometry.degenerate_triangles}</dd>
          <dt>Unexpected boundary edges</dt><dd>{geometry.unexpected_boundary_edges}</dd>
        </dl>
      </section>}
    </div>
  </div>
}

export function QualityReport({ result, config, initialPhase, back }: {result:RunResult; config:RunRequest; initialPhase:number|'all'; back:()=>void}) {
  const [phase,setPhase] = useState<number | 'all'>(initialPhase)
  const [surface,setSurface] = useState<Surface|'both'>('both')
  const [direction,setDirection] = useState<Direction|'both'>('both')
  const unitSuffix = distanceUnitSuffix(config.unit)
  const showReference = phase === 'all' || phase === config.reference
  const rows = filterMetrics(result.metrics,phase,surface,direction).filter(row => row.phase !== config.reference)
  return <main className="quality-report wizard-page">
    <PageHeader title="Quality Report" detail={unitSuffix && <span>Distance{unitSuffix}</span>} />
    <PageBody>
      <div className="report-filters">
        <label>Phase <select value={phase} onChange={event => setPhase(event.target.value === 'all' ? 'all' : Number(event.target.value))}>
          <option value="all">All phases</option>{config.pairs.map(pair => <option key={pair.phase} value={pair.phase}>Phase {pair.phase}{pair.phase === config.reference ? ' (Reference)' : ''}</option>)}
        </select></label>
        <label>Surface <select value={surface} onChange={event => setSurface(event.target.value as Surface|'both')}>
          <option value="both">Both</option>{surfacesToMeasure.map(key => <option key={key} value={key}>{surfaceNames[key]}</option>)}
        </select></label>
        <label>Direction <select className="report-direction-select" value={direction} onChange={event => setDirection(event.target.value as Direction|'both')}>
          <option value="both">Both</option>{directions.map(key => <option key={key} value={key}>{directionLabels[key]}</option>)}
        </select></label>
      </div>
      {!showReference && !rows.length && <p className="muted">No target-phase measurements match these filters.</p>}
      <div className="table-frame report-table app-scroll" role="region" aria-label="Distance measurements" tabIndex={0}><table className="data-table">
        <thead><tr><th>Phase</th><th>Surface</th><th>Direction</th><MetricHeaders directional /></tr></thead>
        <tbody>
          {showReference && <tr data-reference="true"><th scope="row">Phase {config.reference} (Reference)</th>
            <td></td><td></td><td></td><td></td><td></td></tr>}
          {rows.map(row => <tr key={`${row.phase}-${row.surface}-${row.direction}`}>
          <th scope="row">Phase {row.phase}</th><td>{surfaceNames[row.surface]}</td><td>{directionLabels[row.direction]}</td>
          <td>{formatContinuous(row.asd)}</td><td>{formatContinuous(row.rms)}</td><td>{formatContinuous(row.p95)}</td>
        </tr>)}</tbody>
      </table></div>
    </PageBody>
    <Footer><button className="primary" onClick={back}><ArrowLeft /> Back to Run Summary</button></Footer>
  </main>
}

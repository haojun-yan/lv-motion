import { Fragment } from 'react'
import { cpuThreadError, formatParameterValue, hasSearchParameters, modes, parameterKeys, parametersValid, selectedOutputs, timeLimitValue, interpolationMethods, interpolationValid, type ComputeSettings, type Hardware } from './model'
import { InlineMath } from './math'
import { formatContinuous } from './presentation'
import type { Progress, RunRequest } from './run'
import { Footer, LddmmParameterLabel, videoSettingsValid } from './settings'
import { PageBody, PageHeader } from './shell'
type EditTarget = 'import' | 'parameters' | 'interpolation' | 'output'

function reviewAlert(status: Progress | null, error: string, reference: number) {
  if (status?.state === 'cancelled') return {title: 'Run cancelled', message: error}
  const failedRun = status?.state === 'failed' && error === (status.error || 'Run failed.')
  if (failedRun && /\bcuda(?:\s+error)?\s*:?\s+out of memory\b|\btorch\.cuda\.OutOfMemoryError\b|\bCUDA_ERROR_OUT_OF_MEMORY\b/i.test(error)) {
    return {title: 'Insufficient GPU memory', message: 'The selected GPU ran out of memory during this run.'}
  }
  const geometry = failedRun ? status.geometryFailure : undefined
  switch (geometry?.stage) {
    case 'reference':
      return {title: 'Reference mesh validation failed',
        message: `The endocardial and epicardial meshes for reference Phase ${geometry.phase ?? reference} failed geometric validation. Registration did not start.`}
    case 'registration':
      return {title: 'Registered mesh validation failed',
        message: `The registered endocardial and epicardial meshes${geometry.phase === undefined ? '' : ` for Phase ${geometry.phase}`} failed geometric validation.`}
    case 'interpolation':
      return {title: 'Motion interpolation validation failed',
        message: 'The interpolated motion failed geometric validation. See the run log for the failing frame or time sample.'}
    default:
      return {title: 'Run failed', message: error}
  }
}

export default function Review({config,compute,hardware,error,edit,back,start,viewLog,status,busy}: {
  config:RunRequest;compute:ComputeSettings;hardware:Hardware;error:string;edit:(target:EditTarget)=>void;back:()=>void;start:()=>void;viewLog:()=>void;status:Progress|null;busy:boolean
}) {
  const {folder,pairs,reference,parameters,interpolation,output} = config
  const alert = reviewAlert(status, error, reference)
  const artifacts = status?.artifacts
  const savedFolder = artifacts?.path?.replaceAll('/', '\\').replace(/\\+$/, '')
  const isTpe = hasSearchParameters(parameters)
  const searchKeys = parameterKeys.filter(key => parameters.search[key].active)
  const fixedKeys = parameterKeys.filter(key => !parameters.search[key].active)
  const outputs = selectedOutputs(output, interpolation.enabled)
  const videoEnabled = interpolation.enabled && modes.some(surface => output.videos[surface].enabled)
  const parameterError = !interpolationValid(interpolation) || !parametersValid(parameters) ||
    (compute.device === 'cpu' && cpuThreadError(compute.cpuThreads, hardware.logicalProcessors))
  const setupError = parameterError ? 'Check parameter settings before starting the run.'
    : outputs.length && !output.folder ? 'Choose an output folder for the selected files.'
    : videoEnabled && !videoSettingsValid(output) ? 'Check video settings before starting the run.' : ''
  return <main className="wizard-page">
    <PageHeader title="Review and Run" />
    <PageBody className="review-page">
      <p className="muted">Selected files will be exported after a successful run.</p>
      {error && <div className="error-box review-alert" role="alert">
        <strong>{alert.title}</strong><p>{alert.message}</p>
        {savedFolder && artifacts?.files.map(file =>
          <p key={file}>Output file: {savedFolder}{'\\'}{file}</p>)}
        {status && <button onClick={viewLog}>View Log</button>}
      </div>}
      <section><div className="section-heading"><h2>Input Meshes</h2><button className="link" onClick={() => edit('import')}>Edit<span className="sr-only"> input meshes</span></button></div>
        {folder.sources.map(source => <p className="folder-caption" key={source.token}>{source.label}</p>)}
        <p>{pairs.length} Paired Phases · Reference Phase <InlineMath tex="=" /> Phase {reference}
          {config.unit === 'mm' && ' · mm'}{config.space && ` · ${config.space}`}</p>
        {config.warnings.map(w => <p key={w} className="warning-text">{w}</p>)}</section>
      <section><div className="section-heading"><h2>Parameter Settings</h2><button className="link" onClick={() => edit('parameters')}>Edit<span className="sr-only"> parameter settings</span></button></div>
        {isTpe && <p><strong>TPE Search</strong> · {parameters.stop.kind === 'time'
          ? `${formatContinuous(timeLimitValue(parameters.stop))} ${parameters.stop.timeUnit}` : `${parameters.stop.trials} trials`}
          {searchKeys.map(key => <Fragment key={key}>
            {' · '}<LddmmParameterLabel parameter={key} /> <InlineMath tex="=" />{' '}
            <span className="inline-range">{formatParameterValue(key, parameters.search[key].lower)}<span className="inline-range-separator">–</span>{formatParameterValue(key, parameters.search[key].upper)}</span>
          </Fragment>)}</p>}
        {fixedKeys.length > 0 && <p><strong>Fixed Values</strong>{fixedKeys.map(key => <Fragment key={key}>
          {' · '}<LddmmParameterLabel parameter={key} /> <InlineMath tex="=" /> {formatParameterValue(key, parameters.manual[key])}
        </Fragment>)}</p>}
        <p><strong>Compute Device</strong> · {compute.device === 'cpu'
          ? <>CPU · Threads <InlineMath tex="=" /> {Number.isFinite(compute.cpuThreads) ? compute.cpuThreads : '—'}</>
          : `GPU · ${hardware.gpuName}`}</p>
        <p><strong>Intersection Handling</strong> · Tight-Inclusion {config.intersection?.tightInclusion === false ? 'Off' : 'On'} · IPC {config.intersection?.ipc === false ? 'Off' : 'On'}</p>
        <p><strong>Motion Interpolation</strong> · {interpolation.enabled ? <>{interpolationMethods[interpolation.method]} · Samples per Cycle <InlineMath tex="=" /> {interpolation.samplesPerCycle}</> : 'Off'}</p>
      </section>
      <section><div className="section-heading"><h2>Output Settings</h2><button className="link" onClick={() => edit('output')}>Edit<span className="sr-only"> output settings</span></button></div>
        {output.folder && <p className="folder-caption">{output.folder.label}</p>}
        <p>{outputs.map(file => file.label).join(' · ') || 'No exported files selected.'}</p></section>
    </PageBody>
    <Footer status={setupError}><button disabled={busy} onClick={back}>Back</button><button className="primary" disabled={busy || Boolean(setupError)} onClick={start}>{busy ? 'Verifying inputs…' : 'Start Run'}</button></Footer>
  </main>
}

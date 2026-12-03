import { useEffect, useId, useMemo, useRef, useState, type Dispatch, type ReactNode, type Ref, type SetStateAction } from 'react'
import { FolderOpen, RotateCcw } from 'lucide-react'
import { HelpTooltip } from './help'
import { PageBody, PageHeader } from './shell'
import { InlineMath } from './math'
import { MeshViewport, type SurfaceMode, type Surfaces } from './scene'
import { api, loadPair } from './run'
import type { MeshInput, Pair } from './pairing'
import { cpuThreadError, computeDefaults, defaultIntersection, defaultInterpolation, defaultOutput, defaultParameters, editSearchBound, hasSearchParameters,
  interpolationMethods, interpolationValid, lddmmParameterError, modes, motionArchive, outputFiles, parameterKeys, parameterLabels, parameterName, parametersValid,
  type Hardware, recommendedSampler, resetVideoSettings, samplerParameterError, searchRangeErrors, stopLimitError,
  surfaceNames, timeLimitValue, timeUnitSeconds, type ComputeSettings, type Destination, type Interpolation,
  type IntersectionSettings, type Output, type ParameterKey, type Parameters, type TimeUnit } from './model'

export function Footer({ children, status }: {children: ReactNode; status?: ReactNode}) {
  return <footer className="page-footer"><span>{status}</span><div className="actions">{children}</div></footer>
}
type NumberControlProps = {
  value: number; onValue: (value: number) => void; label: string
  step?: number | 'any'; min?: number; max?: number; error?: string; disabled?: boolean
}

export function NumberControl({value, onValue, label, step = 1, min, max, error, disabled}: NumberControlProps) {
  const errorId = useId()
  return <>
    <input type="number" aria-label={label} aria-invalid={error ? true : undefined} aria-describedby={error ? errorId : undefined}
      value={Number.isNaN(value) ? '' : value} onChange={event => onValue(event.currentTarget.valueAsNumber)}
      {...{step, min, max, disabled}} />
    {error && <span className="field-error parameter-field-error" id={errorId}>{error}</span>}
  </>
}

function LddmmNumberControl({parameter, ...props}: Pick<NumberControlProps, 'value' | 'onValue' | 'label' | 'error'> & {
  parameter: ParameterKey
}) {
  const { integerMinimum } = parameterLabels[parameter]
  return <NumberControl {...props} min={integerMinimum ?? 0} step={integerMinimum === undefined ? 'any' : 1} />
}

const lddmmHelp = {
  sigma_v_over_L: { identifier: 'deformation_kernel_width', explanation: 'Sets the deformation kernel width relative to the model size. Larger values spread motion over a wider area.' },
  sigma_w_over_sigma_v: { identifier: 'kernel_width', explanation: 'Sets the varifold attachment kernel width relative to the deformation kernel width. Smaller ratios emphasize finer surface detail.' },
  iterations: { identifier: 'max_iterations', explanation: 'Caps the number of optimizer updates per fit. A higher limit gives the optimizer more time to converge.' },
  number_of_time_points: { identifier: 'number_of_time_points', explanation: 'Sets the number of time points used to integrate the deformation. More points give finer integration and take longer.' },
}

const samplerFields = [
  { key: 'startup', label: 'Number of Startup Trials', identifier: 'n_startup_trials', explanation: 'Sets how many random trials finish before TPE starts using past results to guide the search.' },
  { key: 'candidates', label: 'Number of EI Candidates', identifier: 'n_ei_candidates', explanation: 'Sets how many candidates TPE evaluates for expected improvement (EI) when choosing the next trial.' },
] as const

function KernelRatio({parameter}: {parameter: ParameterKey}) {
  const {ratio} = parameterLabels[parameter]
  if (!ratio) return null
  const [numerator, denominator] = ratio
  return <InlineMath className="kernel-ratio" tex={`(\\sigma_{${numerator}}/${denominator === 'L' ? 'L' : `\\sigma_{${denominator}}`})`} />
}

export function LddmmParameterLabel({ parameter }: { parameter: ParameterKey }) {
  const {title, ratio} = parameterLabels[parameter]
  return ratio ? <>{title} <KernelRatio parameter={parameter} /></> : title
}

function ParameterHelp({ label, identifier, explanation, parameter }: {
  label: ReactNode; identifier: string; explanation: string; parameter?: ParameterKey
}) {
  return <HelpTooltip label={label}><code>{identifier}</code>
    {parameter && parameterLabels[parameter].ratio && <> <KernelRatio parameter={parameter} /></>}
    <br />{explanation}</HelpTooltip>
}

function PanelReset({ scope, onReset, disabled }: { scope: string; onReset: () => void; disabled?: boolean }) {
  return <button type="button" className="link panel-reset" aria-label={`Reset to Default ${scope}`} onClick={onReset} disabled={disabled}>
    <RotateCcw aria-hidden="true" />
  </button>
}

export function ParameterSettings({ parameters, compute, hardware, intersection, interpolation, focusInterpolation, onChange, onCompute, onIntersection, onInterpolation, back, next }: {
  parameters: Parameters; compute: ComputeSettings; hardware: Hardware; interpolation: Interpolation; focusInterpolation?: boolean
  intersection: IntersectionSettings; onIntersection: (settings: IntersectionSettings) => void
  onCompute: (settings: ComputeSettings) => void
  onChange: (params: Parameters) => void; onInterpolation: (settings: Interpolation) => void; back: () => void; next: () => void
}) {
  const validMotion = interpolationValid(interpolation)
  const threadError = compute.device === 'cpu' ? cpuThreadError(compute.cpuThreads, hardware.logicalProcessors) : undefined
  const valid = parametersValid(parameters) && validMotion && !threadError
  const tpe = hasSearchParameters(parameters)
  const { stop } = parameters
  const interpolationSwitch = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (focusInterpolation) interpolationSwitch.current?.focus()
  }, [focusInterpolation])

  const update = (patch: Partial<Parameters>) => onChange({...parameters, ...patch})
  function resetLddmmParameters() {
    const search = { ...defaultParameters.search }
    for (const key of parameterKeys) {
      search[key] = { ...search[key], active: parameters.search[key].active }
    }
    update({manual: defaultParameters.manual, search})
  }
  return <main className="wizard-page parameter-settings">
    <PageHeader title="Parameter Settings" />
    <PageBody className="parameter-page">
      <div className="table-frame"><table className="data-table parameter-table" role="table" aria-label="LDDMM parameter settings">
        <thead role="rowgroup"><tr role="row">
          <th scope="col" role="columnheader"><HelpTooltip label="LDDMM Parameter">
            Large Deformation Diffeomorphic Metric Mapping (LDDMM) aligns shapes using smooth, invertible deformations.
            In cardiac motion analysis, it can align a reference mesh to target meshes across cardiac phases.
          </HelpTooltip></th>
          <th scope="col" role="columnheader"><HelpTooltip label="Mode">
            Choose Search to tune this parameter with a Tree-structured Parzen Estimator (TPE).
            Choose Fixed to use the default value or enter your own.
          </HelpTooltip></th>
          <th scope="col" role="columnheader" aria-label="Range / Value">
            <HelpTooltip label={<span className="parameter-value-label"><span>Range</span>{' '}<span>/</span>{' '}<span>Value</span></span>}>
              In Search mode, enter the lower and upper bounds of the search range. In Fixed mode, enter the value to use throughout the run.
            </HelpTooltip>
            <PanelReset scope="LDDMM parameters" onReset={resetLddmmParameters} />
          </th>
        </tr></thead>
        <tbody role="rowgroup">{parameterKeys.map(key => {
          const row = parameters.search[key]
          const name = parameterName(key)
          const updateRow = (edited: typeof row) => update({search: {...parameters.search, [key]: edited}})
          const errors = searchRangeErrors(key, row)
          const fixedValue = parameters.manual[key]
          return <tr key={key} role="row">
            <th scope="row" role="rowheader"><ParameterHelp label={<LddmmParameterLabel parameter={key} />} parameter={key} {...lddmmHelp[key]} /></th>
            <td role="cell"><div className="parameter-mode-switch" role="radiogroup" aria-label={`Mode for ${name}`}>
              {(['Search', 'Fixed'] as const).map(mode => <label key={mode}>
                <input type="radio" className="sr-only" name={`mode-${key}`} checked={row.active === (mode === 'Search')}
                  onChange={() => updateRow({...row, active: mode === 'Search'})} />
                <span>{mode}</span>
              </label>)}
            </div></td>
            <td role="cell"><div className="parameter-range">
              {row.active ? (['lower', 'upper'] as const).map(bound => {
                const limit = bound === 'lower' ? 'Lower Limit' : 'Upper Limit'
                return <div className={`parameter-${bound}`} key={bound}>
                  <LddmmNumberControl parameter={key} value={row[bound]} label={`${name} ${limit}`}
                    error={errors[bound]} onValue={value => updateRow(editSearchBound(key, row, bound, value))} />
                </div>
              }) : <div className="parameter-fixed">
                <LddmmNumberControl parameter={key} value={fixedValue} label={name} error={lddmmParameterError(key, fixedValue)}
                  onValue={value => update({manual: {...parameters.manual, [key]: value}})} />
              </div>}
              {row.active && <span className="parameter-range-separator" aria-hidden="true">–</span>}
            </div></td>
          </tr>
        })}</tbody>
      </table></div>
      <ComputeDevicePanel hardware={hardware} settings={compute} threadError={threadError} onChange={onCompute} />
      {tpe && <section className="parameter-panel" aria-label="TPE settings">
          <div className="parameter-panel-row">
            <h3 className="parameter-panel-title">TPE Parameter Settings</h3>
            <div className="parameter-panel-controls sampler-fields">
              {samplerFields.map(({key,label,identifier,explanation}) =>
                <label key={key}><ParameterHelp {...{label,identifier,explanation}} />
                  <NumberControl label={label} value={parameters.sampler[key]} min={key === 'startup' ? 0 : 1}
                    error={samplerParameterError(key, parameters.sampler[key])}
                    onValue={value => update({sampler:{...parameters.sampler,[key]:value}})} /></label>)}
            </div>
            <PanelReset scope="TPE parameters" onReset={() => update({sampler: {...recommendedSampler}})} />
          </div>
          <div className="parameter-panel-row">
            <h3 className="parameter-panel-title" id="stop-heading">
              <HelpTooltip label="TPE Stop Condition">
                Sets when the TPE search ends. Choose a time limit or a maximum number of trials.
              </HelpTooltip>
            </h3>
            <div className="parameter-panel-controls stop-picker" role="group" aria-labelledby="stop-heading">
              <div className="stop-options">
                <label className="field"><input type="radio" name="stop" checked={stop.kind === 'time'} onChange={() => update({stop:{...stop,kind:'time'}})} /> Time Limit</label>
                <label className="field"><input type="radio" name="stop" checked={stop.kind === 'trials'} onChange={() => update({stop:{...stop,kind:'trials'}})} /> Trial Limit</label>
              </div>
              {stop.kind === 'time' && <span className="stop-limit-field">
                <NumberControl label="Time Limit Value" value={timeLimitValue(stop)} min={0} step="any" error={stopLimitError(stop)}
                  onValue={value => update({stop:{...stop,timeSeconds:value * timeUnitSeconds[stop.timeUnit]}})} />
                <select aria-label="Time Limit Unit" value={stop.timeUnit}
                  onChange={event => update({stop:{...stop,timeUnit:event.target.value as TimeUnit}})}>
                  {Object.keys(timeUnitSeconds).map(unit => <option key={unit} value={unit}>{unit}</option>)}
                </select>
              </span>}
              {stop.kind === 'trials' && <span className="stop-limit-field">
                <NumberControl label="Trial Limit" value={stop.trials} min={1} error={stopLimitError(stop)}
                  onValue={trials => update({stop:{...stop,trials}})} />
                <span>trials</span>
              </span>}
            </div>
            <PanelReset scope="TPE stop condition" onReset={() => update({stop: {...defaultParameters.stop}})} />
          </div>
      </section>}
      <section className="parameter-panel" aria-labelledby="intersection-heading">
        <div className="parameter-panel-row">
          <h3 className="parameter-panel-title" id="intersection-heading">Intersection Handling</h3>
          <div className="parameter-panel-controls intersection-fields">
            <IntersectionSwitch label="Tight-Inclusion" checked={intersection.tightInclusion} disabled={intersection.ipc}
              onChange={tightInclusion => onIntersection({...intersection, tightInclusion})}>
              Locates where and when mesh intersections occur.
            </IntersectionSwitch>
            <IntersectionSwitch label="IPC" checked={intersection.ipc}
              onChange={ipc => onIntersection({ipc, tightInclusion: ipc || intersection.tightInclusion})}>
              Constrains vertex motion to avoid mesh intersections.
            </IntersectionSwitch>
          </div>
        </div>
      </section>
      <MotionInterpolationPanel settings={interpolation} valid={validMotion} switchRef={interpolationSwitch} onChange={onInterpolation} />
    </PageBody>
    <Footer>
      <button onClick={back}>Back</button><button className="primary" disabled={!valid} onClick={next}>Continue</button>
    </Footer>
  </main>
}

function IntersectionSwitch({label, checked, disabled, onChange, children}: {
  label: string; checked: boolean; disabled?: boolean; onChange: (value: boolean) => void; children: ReactNode
}) {
  const id = useId()
  return <HelpTooltip renderTarget={target => <span className="intersection-option" {...target}>
    <label htmlFor={id} tabIndex={disabled ? 0 : undefined} aria-describedby={target['aria-describedby']}>{label}</label>
    <input id={id} type="checkbox" role="switch" aria-describedby={target['aria-describedby']} checked={checked}
      disabled={disabled} onChange={event => onChange(event.target.checked)} />
  </span>}>{children}</HelpTooltip>
}

function ComputeDevicePanel({ settings, threadError, onChange, hardware }: {
  settings: ComputeSettings; hardware: Hardware; threadError?: string; onChange: (settings: ComputeSettings) => void
}) {
  const { gpuName, physicalCores, logicalProcessors } = hardware
  return <section className="parameter-panel" aria-labelledby="compute-device-heading">
    <div className="parameter-panel-row">
      <h3 className="parameter-panel-title" id="compute-device-heading">Compute Device</h3>
      <div className="parameter-panel-controls compute-device-fields">
        <div className="parameter-mode-switch compute-device-switch" role="radiogroup" aria-labelledby="compute-device-heading">
          {(['cpu', 'gpu'] as const).map(device => <label key={device}>
            <input type="radio" className="sr-only" name="compute-device" disabled={device === 'gpu' && !hardware.gpuAvailable} checked={settings.device === device}
              onChange={() => onChange({ ...settings, device })} />
            <span>{device.toUpperCase()}</span>
          </label>)}
        </div>
        {settings.device === 'gpu' ? <span className="gpu-model">{gpuName}</span> :
          <label className="compute-thread-field">
            <span>CPU Threads</span>
            <NumberControl label="CPU Threads" value={settings.cpuThreads} min={1} max={logicalProcessors}
              error={threadError} onValue={cpuThreads => onChange({ ...settings, cpuThreads })} />
            <small><span className="inline-range">1<span className="inline-range-separator">–</span>{logicalProcessors}</span> · Default: {physicalCores}</small>
          </label>}
      </div>
      {!hardware.gpuAvailable && <small>{hardware.gpuReason}</small>}
      <PanelReset scope="compute device" onReset={() => onChange(computeDefaults(hardware))} />
    </div>
  </section>
}

function MotionInterpolationPanel({ settings, valid, switchRef, onChange }: {
  settings: Interpolation; valid: boolean
  switchRef: Ref<HTMLInputElement>; onChange: (settings: Interpolation) => void
}) {
  return <section className="parameter-panel" aria-labelledby="interpolation-heading">
    <div className="parameter-panel-row">
      <div className="parameter-panel-title interpolation-title">
        <h3 id="interpolation-heading"><label htmlFor="motion-interpolation">Motion Interpolation</label></h3>
        <input ref={switchRef} id="motion-interpolation" type="checkbox" role="switch" aria-labelledby="interpolation-heading"
          checked={settings.enabled} onChange={event => onChange({...settings, enabled: event.target.checked})} />
      </div>
      <div className="parameter-panel-controls interpolation-fields">
        <label>Method
          <select disabled={!settings.enabled} value={settings.method}
            onChange={event => onChange({ ...settings, method: event.target.value as Interpolation['method'] })}>
            {Object.entries(interpolationMethods).map(([method, label]) => <option key={method} value={method}>{label}</option>)}
          </select>
        </label>
        <label>Samples per Cycle
          <NumberControl label="Samples per Cycle" value={settings.samplesPerCycle} disabled={!settings.enabled}
            min={2} error={valid ? undefined : 'Enter a whole number of at least 2.'}
            onValue={samplesPerCycle => onChange({ ...settings, samplesPerCycle })} />
        </label>
      </div>
      <PanelReset scope="motion interpolation" disabled={!settings.enabled} onReset={() => onChange({ ...defaultInterpolation })} />
    </div>
  </section>
}

const videoFieldGroups = [
  { title:'View Angle', fields:[
    {key:'azimuth', label:'Azimuth', unit:'°', min:-360, max:360, step:1},
    {key:'elevation', label:'Elevation', unit:'°', min:-90, max:90, step:1},
  ] },
  { title:'Video Playback', fields:[
    {key:'duration', label:'Duration', unit:'s', min:1, max:60, step:1},
    {key:'fps', label:'Frame rate', unit:'fps', min:2, max:60, step:1},
  ] },
  { title:'Text Size', fields:[
    {key:'titleSize', label:'Title size', unit:'pt', min:8, max:72, step:1},
    {key:'tickSize', label:'Tick size', unit:'pt', min:8, max:48, step:1},
    {key:'axisSize', label:'Coordinate label size', unit:'pt', min:8, max:72, step:1},
  ] },
] as const
const videoFields = videoFieldGroups.flatMap(({fields}) => [...fields])

export function videoSettingsValid(output: Output) {
  return videoFields.every(field => Number.isFinite(output[field.key]) && output[field.key] >= field.min && output[field.key] <= field.max) &&
    Number.isInteger(output.fps) && [output.endoOpacity, output.epiOpacity].every(value => value >= 0 && value <= 100)
}

function ColorControl({label, value, onChange, onValidity}: {label: string; value: string; onChange: (value: string) => void; onValidity:(valid:boolean) => void}) {
  const [draft, setDraft] = useState(value)
  useEffect(() => setDraft(value), [value])
  function update(text: string) {
    const candidate = text.startsWith('#') ? text : '#' + text
    const valid = /^#[\dA-Fa-f]{6}$/.test(candidate)
    setDraft(text)
    onValidity(valid)
    if (valid) onChange(candidate.toUpperCase())
  }
  return <div className="field color-controls">
    <input type="color" aria-label={`${label} color picker`} value={value} style={{backgroundColor: value}} onChange={event => update(event.target.value)} />
    <input type="text" spellCheck={false} maxLength={7} aria-label={`${label} hex color`} aria-invalid={!/^#?[\dA-Fa-f]{6}$/.test(draft)} value={draft} onChange={event => update(event.target.value)} />
  </div>
}

export function OutputSettings({ output, interpolationEnabled, onChange, folder, pair, back, next, unit }: {
  output: Output; interpolationEnabled: boolean; onChange: Dispatch<SetStateAction<Output>>; folder: MeshInput; pair: Pair; unit: string; back: () => void; next: () => void
}) {
  const [mode, setMode] = useState<SurfaceMode>('whole')
  const [source, setSource] = useState<Surfaces | null>(null)
  const [previewError, setPreviewError] = useState('')
  const [browseError, setBrowseError] = useState('')
  const [folderPath, setFolderPath] = useState<string | null>(null)
  const [browsing, setBrowsing] = useState(false)
  const [colorsValid, setColorsValid] = useState({endo:true,epi:true})
  const [colorReset, setColorReset] = useState(0)
  const patch = (values: Partial<Output>) => onChange(previous => ({ ...previous, ...values }))
  const count = outputFiles(output, interpolationEnabled).length
  const videoEnabled = interpolationEnabled && modes.some(surface => output.videos[surface].enabled)
  const compatible = !videoEnabled || (videoSettingsValid(output) && colorsValid.endo && colorsValid.epi)
  function resetVideo() {
    onChange(resetVideoSettings)
    setColorsValid({endo:true,epi:true})
    setColorReset(previous => previous + 1)
  }
  useEffect(() => {
    let active = true
    setSource(null)
    setPreviewError('')
    loadPair(folder,pair).then(data => { if (active) setSource(data) }).catch(error => { if (active) setPreviewError(error.message) })
    return () => { active = false }
  }, [folder,pair])
  async function browse(path?: string) {
    setBrowsing(true)
    setBrowseError('')
    try {
      const selection = await api<Destination | null>('folder', {kind:'output',path})
      if (selection) {
        patch({folder:selection})
        setFolderPath(null)
      }
    } catch (error) {
      setBrowseError((error as Error).message)
    } finally {
      setBrowsing(false)
    }
  }
  const safePreview = useMemo(() => {
    const fallback = Object.fromEntries(videoFields.filter(field => !Number.isFinite(output[field.key])).map(field => [field.key, field.min]))
    return {...output, unit, ...fallback, endoOpacity: Number.isFinite(output.endoOpacity) ? output.endoOpacity : defaultOutput.endoOpacity,
      epiOpacity: Number.isFinite(output.epiOpacity) ? output.epiOpacity : defaultOutput.epiOpacity}
  }, [output, unit])
  return <main className="wizard-page">
    <PageHeader title="Output Settings" />
    <PageBody>
      <div className="output-grid">
        <section className="settings-panel">
          <h2 className="panel-heading output-card-heading">Output Files</h2>
          <div className="settings-body output-files-body">
            <form className="field folder-row" onSubmit={event => {event.preventDefault(); if (folderPath?.trim()) void browse(folderPath.trim())}}>
              <input aria-label="Output folder" value={folderPath ?? output.folder?.label ?? ''} placeholder="Choose or enter an output folder" onChange={event => setFolderPath(event.target.value)} />
              {folderPath !== null && <button type="submit" disabled={browsing || !folderPath.trim()}>Use Folder</button>}
              <button type="button" onClick={() => void browse()} disabled={browsing}><FolderOpen /> {browsing ? 'Selecting…' : 'Browse'}</button>
            </form>
            {browseError && <p className="field-error" role="alert">{browseError}</p>}
            {modes.map(surface => <div className="file-option" key={surface}>
              <label><input type="checkbox" disabled={!interpolationEnabled} checked={interpolationEnabled && output.videos[surface].enabled} onChange={event => patch({videos:{...output.videos,[surface]:{...output.videos[surface],enabled:event.target.checked}}})} /> {surfaceNames[surface]} motion video</label>
              <select aria-label={`${surfaceNames[surface]} video format`} disabled={!interpolationEnabled || !output.videos[surface].enabled} value={output.videos[surface].format}
                onChange={event => patch({videos:{...output.videos,[surface]:{...output.videos[surface],format:event.target.value as 'mp4'|'avi'}}})}><option value="mp4">MP4</option><option value="avi">AVI</option></select>
            </div>)}
            <label className="file-check"><input type="checkbox" checked={output.motion} onChange={event => patch({motion:event.target.checked})} /> {`${motionArchive(interpolationEnabled).label} (.npz)`}</label>
            <label className="file-check"><input type="checkbox" checked={output.quality} onChange={event => patch({quality:event.target.checked})} /> Quality report (.csv)</label>
            <label className="file-check"><input type="checkbox" checked={output.log} onChange={event => patch({log:event.target.checked})} /> Run log (.txt)</label>
          </div>
        </section>
        <section className="settings-panel preview-panel" aria-label="Static reference preview">
          <div className="panel-heading section-heading output-card-heading"><h2>Preview</h2>
            <select aria-label="Preview surface" value={mode} onChange={event => setMode(event.target.value as SurfaceMode)}>
              {modes.map(surface => <option key={surface} value={surface}>{surfaceNames[surface]}</option>)}
            </select>
          </div>
          <div className="preview-content">
            {source ? <MeshViewport surfaces={source} mode={mode} time={pair.t} view={safePreview} /> :
              <p role={previewError ? 'alert' : 'status'}>{previewError || 'Loading reference meshes…'}</p>}
          </div>
        </section>
        <section className="settings-panel video-settings-panel">
          <div className="panel-heading section-heading video-heading">
            <h2>Video Settings</h2>
            <PanelReset scope="video settings" onReset={resetVideo} />
          </div>
          <div className="settings-body video-settings-body">
            {videoFieldGroups.map(({title,fields}) => <div key={title} role="group" aria-label={title}
              className={`video-field-group${title === 'Text Size' ? ' video-text-size' : ''}`}>
              <h3>{title}</h3>
              {fields.map(({key,label,unit,min,max,step}) => <label key={key}>
                <span>{label} ({unit === '°' ? <InlineMath tex="{}^\circ" /> : unit})</span>
                <NumberControl label={`${label} (${unit})`} value={output[key]} onValue={value => patch({[key]:value})} {...{min,max,step}} />
              </label>)}
            </div>)}
            <div className="surface-settings">
              <div className="surface-row surface-head" aria-hidden="true"><span></span><span>Color</span><span>Opacity (<InlineMath tex="\%" />)</span></div>
              {([{surface:'endo',color:'endoColor',opacity:'endoOpacity'},{surface:'epi',color:'epiColor',opacity:'epiOpacity'}] as const).map(({surface,color,opacity}) =>
                <div className="surface-row" key={surface}>
                  <strong>{surfaceNames[surface]}</strong><ColorControl key={colorReset} label={surfaceNames[surface]} value={output[color]} onChange={value => patch({[color]:value})} onValidity={valid => setColorsValid(old => ({...old,[surface]:valid}))} />
                  <NumberControl label={`${surfaceNames[surface]} opacity (%)`} value={output[opacity]} onValue={value => patch({[opacity]:value})} min={0} max={100} />
                </div>)}
            </div>
          </div>
        </section>
      </div>
    </PageBody>
    <Footer status={!compatible ? 'Check video settings and hexadecimal colors.' : count && (!output.folder || folderPath !== null) ? 'Confirm where to save the selected files.' : `${count} ${count === 1 ? 'file' : 'files'} selected`}>
      <button onClick={back}>Back</button><button className="primary" disabled={!compatible || Boolean(count && (!output.folder || folderPath !== null)) || (videoEnabled && (Boolean(previewError) || !source))} onClick={next}>Next</button>
    </Footer>
  </main>
}

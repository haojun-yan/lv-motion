import { useEffect, useRef, useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { PageBody, PageHeader, Shell, Steps, WelcomeHeader, stepNames } from './shell'
import { Importer } from './importer'
import type { ImportDraft } from './pairing'
import { computeDefaults, defaultIntersection, defaultInterpolation, defaultOutput, defaultParameters, resetFileSelection, type ComputeSettings, type Hardware, type Interpolation } from './model'
import { api, type Progress, type RunRequest, type RunResult } from './run'
import { Footer, OutputSettings, ParameterSettings } from './settings'
import { FailedRunSummary, QualityReport, RunLog, RunProgress, RunSummary } from './results'
import Review from './Review'

type SetupPage = 'import' | 'parameters' | 'output'
type Page = 'start' | SetupPage | 'review' | 'progress' | 'results' | 'failed' | 'report'
type Input = Pick<RunRequest, 'folder' | 'pairs' | 'reference' | 'fingerprint' | 'space' | 'warnings' | 'unit'>
const descriptions = ['Assign both surfaces to each cardiac phase.', 'Search or set LDDMM parameters and choose how to interpolate motion.', 'Set the output folder, file formats, and video settings.', 'Review the setup and start registration.']

export default function App() {
  const [page,setPage] = useState<Page>('start')
  const [dark,setDark] = useState(false)
  const [draft,setDraft] = useState<ImportDraft|null>(null)
  const [input,setInput] = useState<Input|null>(null)
  const [parameters,setParameters] = useState(defaultParameters)
  const [compute,setCompute] = useState<ComputeSettings|null>(null)
  const [hardware,setHardware] = useState<Hardware|null>(null)
  const [intersection,setIntersection] = useState(defaultIntersection)
  const [interpolation,setInterpolation] = useState(defaultInterpolation)
  const [output,setOutput] = useState(defaultOutput)
  const [editReturn,setEditReturn] = useState(false)
  const [focusInterpolation,setFocusInterpolation] = useState(false)
  const [progress,setProgress] = useState<Progress|null>(null)
  const [result,setResult] = useState<RunResult|null>(null)
  const [phase,setPhase] = useState(1)
  const [comparisonOpen,setComparisonOpen] = useState(false)
  const [logOpen,setLogOpen] = useState(false)
  const [appError,setAppError] = useState('')
  const [runError,setRunError] = useState('')
  const [progressError,setProgressError] = useState('')
  const [busy,setBusy] = useState(false)
  const [job,setJob] = useState('')
  const active = useRef(false)
  const config = input && compute && {...input, parameters, intersection, interpolation, output, compute}
  useEffect(() => {
    api<string>('theme').then(value => setDark(value === 'dark')).catch(e => setAppError(e.message))
    api<Hardware>('hardware').then(hw => {setHardware(hw);setCompute(computeDefaults(hw))}).catch(e => setAppError(e.message))
  }, [])

  useEffect(() => {
    if (!job) return
    let live = true
    let timer: number
    const lines: Progress['log'] = []
    async function read() {
      try {
        const status = await api<Progress>('run/status', {id:job, logOffset:lines.length})
        if (!live) return
        setProgressError('')
        lines.push(...status.log)
        setProgress({...status,log:lines.slice()})
        if (status.state === 'running') {timer = window.setTimeout(read, 450);return}
        if (status.state === 'failed' && status.failure) {
          setPage('failed')
        } else if (status.state === 'completed' || status.state === 'partial' || status.retryable) {
          const summary = await api<RunResult>('run/result', {id:job})
          if (!live) return
          setResult(summary);setPage('results');setComparisonOpen(false)
        } else {
          setRunError(status.error || (status.state === 'cancelled' ? 'Run cancelled.' : 'Run failed.'))
          setPage('review')
        }
        setJob('');active.current=false
      } catch (e) {
        if (live) {setProgressError((e as Error).message);timer=window.setTimeout(read,1500)}
      }
    }
    void read()
    return () => { live=false;window.clearTimeout(timer) }
  }, [job])
  function home() {
    if (active.current) return
    setPage('start');setLogOpen(false);setAppError('');setEditReturn(false)
  }
  function startSetup() {
    setDraft(null);setInput(null);setParameters(defaultParameters)
    if (hardware) setCompute(computeDefaults(hardware))
    setIntersection(defaultIntersection)
    setInterpolation(defaultInterpolation);setOutput(defaultOutput);setResult(null);setProgress(null);setRunError('');setPage('import')
  }
  function goBack(target: Page) {setPage(editReturn ? 'review' : target);setEditReturn(false);setFocusInterpolation(false)}
  function editFailedSetup() {
    setRunError('');setProgress(null);setPage('review')
  }
  function changeInterpolation(settings: Interpolation) {
    if (settings.enabled !== interpolation.enabled) {
      setOutput(current => resetFileSelection(current, settings.enabled))
    }
    setInterpolation(settings)
  }
  function edit(target: SetupPage | 'interpolation') {setEditReturn(true);setFocusInterpolation(target === 'interpolation');setPage(target === 'interpolation' ? 'parameters' : target)}
  async function startRun(retry = false) {
    if (!config || active.current) return
    active.current=true;setBusy(true);setRunError('');setProgress(null);setProgressError('')
    try {
      const started = await api<{id:string}>(retry ? 'run/retry' : 'run/start', retry ? {id:result!.id} : config)
      setPhase(config.pairs.find(p => p.phase !== config.reference)?.phase ?? config.reference)
      setPage('progress');setJob(started.id)
    } catch(e) {setRunError((e as Error).message);active.current=false}
    finally {setBusy(false)}
  }
  async function cancel() {
    if (!job || !active.current) return false
    try {
      await api('run/cancel',{id:job})
      return true
    } catch(e) {setProgressError((e as Error).message);return false}
  }
  const reference = config?.pairs.find(row => row.phase === config.reference)
  const setupSteps: Page[] = ['import','parameters','output']
  let content
  switch (page) {
    case 'start': content = <main className="wizard-page welcome-page">
      <WelcomeHeader />
      <PageBody className="welcome-scroll"><div className="welcome">
        <h1>Start a Registration</h1>
        <p>Align paired endocardial and epicardial meshes across cardiac phases.</p>
        <ol className="welcome-steps">{stepNames.map((name,i) => <li key={name}><span>{i+1}</span><div><h2>{name}</h2><p>{descriptions[i]}</p></div></li>)}</ol>
        <button className="primary get-started" onClick={startSetup}>Get Started <ArrowRight /></button>
      </div></PageBody>
    </main>;break
    case 'import': content = <Importer draft={draft} onDraft={setDraft} onBack={() => goBack('start')}
      onContinue={(folder,pairs,reference,receipt) => {setInput({folder,pairs,reference,...receipt});goBack('parameters')}} />;break
    case 'parameters': content = compute && hardware ? <ParameterSettings {...{parameters,compute,hardware,intersection,interpolation,focusInterpolation}} onChange={setParameters} onCompute={setCompute}
      onIntersection={setIntersection} onInterpolation={changeInterpolation} back={() => goBack('import')} next={() => goBack('output')} /> :
      <main className="wizard-page"><PageHeader title="Parameter Settings" /><PageBody><p role="status">Detecting compute devices…</p></PageBody></main>;break
    case 'output': if(config && reference) content = <OutputSettings unit={config.unit} output={output} interpolationEnabled={interpolation.enabled} folder={config.folder} pair={reference} onChange={setOutput} back={() => goBack('parameters')} next={() => goBack('review')}/>;break
    case 'review': if(config && compute && hardware) content = <Review {...{config,compute,hardware,edit,busy}} error={runError} status={progress} back={() => setPage('output')} start={() => void startRun()} viewLog={() => setLogOpen(true)}/>;break
    case 'progress': content = progress && config ? <RunProgress key={job} {...{config,progress}} cancel={cancel} viewLog={() => setLogOpen(true)}/> :
      <main className="wizard-page">
        <PageHeader title="Run Progress" /><PageBody><p role="status">Starting task…</p></PageBody>
        <Footer><button disabled>View Log</button><button disabled>Stop Run</button></Footer>
      </main>;break
    case 'results': if(config && result) content = <RunSummary {...{result,config,phase,setPhase,dark,comparisonOpen,setComparisonOpen}} retry={() => void startRun(true)} busy={busy} openReport={() => setPage('report')} viewLog={() => setLogOpen(true)}/>;break
    case 'failed': if(progress?.failure) content = <FailedRunSummary failure={progress.failure} progress={progress} viewLog={() => setLogOpen(true)} editSetup={editFailedSetup} />;break
    case 'report': if(config && result) content = <QualityReport {...{result,config}} initialPhase={comparisonOpen ? phase : 'all'} back={() => setPage('results')} />;break
  }
  const wizard = !['start','results','failed','report'].includes(page)
  const visibleError = appError || (page === 'progress' ? progressError : page === 'results' ? runError : '')
  return <Shell onHome={home} homeDisabled={Boolean(job) || busy} dark={dark} error={visibleError}
    onTheme={value => {setDark(value);void api('theme',{value:value ? 'dark' : 'light'}).catch(e => setAppError(e.message))}}>
    {wizard ? <div className="wizard"><Steps active={setupSteps.includes(page) ? setupSteps.indexOf(page) : 3}/>{content}</div> : content}
    {logOpen && <RunLog rows={(page === 'results' ? result?.log : progress?.log) ?? []} close={() => setLogOpen(false)}/>}
  </Shell>
}


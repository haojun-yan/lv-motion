import { createContext, useContext, useEffect, useRef, useState, type PointerEvent, type ReactNode, type UIEvent } from 'react'
import { Check, House, Moon, Sun } from 'lucide-react'
import { HelpTooltipProvider } from './help'

export const stepNames = ['Import Meshes', 'Parameter Settings', 'Output Settings', 'Run']

const ShellContext = createContext<{
  dark: boolean; onTheme: (dark: boolean) => void; onHome: () => void; homeDisabled: boolean; error: string
} | null>(null)

function HeaderActions({ home = true }: { home?: boolean }) {
  const shell = useContext(ShellContext)
  if (!shell) return null
  return <div className="header-actions">
    <button type="button" aria-label={shell.dark ? 'Switch to light theme' : 'Switch to dark theme'}
      onClick={() => shell.onTheme(!shell.dark)}>{shell.dark ? <Sun /> : <Moon />}</button>
    {home && <button type="button" aria-label="Home" disabled={shell.homeDisabled} onClick={shell.onHome}>
      <House aria-hidden="true" />
    </button>}
  </div>
}

export function PageHeader({ title, detail }: { title: string; detail?: ReactNode }) {
  return <header className="page-header">
    <div className="page-heading-copy"><h1>{title}</h1>{detail}</div>
    <HeaderActions />
  </header>
}

export function WelcomeHeader() {
  return <header className="welcome-header"><HeaderActions home={false} /></header>
}

export function PageBody({ className = '', children }: { className?: string; children: ReactNode }) {
  const error = useContext(ShellContext)?.error
  return <div className={`page-content app-scroll ${className}`} tabIndex={0}>
    {error && <p className="error-box app-error" role="alert">{error}</p>}
    {children}
  </div>
}

export function Shell({ children, onHome, dark, onTheme, homeDisabled, error }: {
  children: ReactNode; onHome: () => void; homeDisabled: boolean; dark: boolean; onTheme: (dark: boolean) => void; error: string
}) {
  return <ShellContext.Provider value={{dark, onTheme, onHome, homeDisabled, error}}>
    <div className={`app-stage ${dark ? 'dark' : ''}`}>
      <ScrollActivity>{children}</ScrollActivity>
    </div>
  </ShellContext.Provider>
}

function ScrollActivity({ children }: { children: ReactNode }) {
  const [timers] = useState(() => new Map<HTMLElement, number>())
  const edge = useRef<HTMLElement | null>(null)
  const holdingEdge = useRef(false)
  useEffect(() => () => {
    timers.forEach(timer => window.clearTimeout(timer))
    timers.clear()
  }, [timers])

  function setEdge(area: HTMLElement | null) {
    if (edge.current === area) return
    if (edge.current) delete edge.current.dataset.scrollEdge
    if (area) area.dataset.scrollEdge = ''
    edge.current = area
  }

  function gutterAt(event: PointerEvent<HTMLDivElement>) {
    const area = event.target
    if (event.pointerType === 'touch' || !(area instanceof HTMLElement) ||
      !area.classList.contains('app-scroll') || area.scrollHeight <= area.clientHeight) return null
    const bounds = area.getBoundingClientRect()
    const x = bounds.left + area.clientLeft + area.clientWidth
    const y = bounds.top + area.clientTop
    return event.clientX >= x && event.clientX < bounds.right &&
      event.clientY >= y && event.clientY < y + area.clientHeight ? area : null
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    if (holdingEdge.current && (event.buttons & 1)) return
    holdingEdge.current = false
    setEdge(gutterAt(event))
  }

  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return
    const area = gutterAt(event)
    holdingEdge.current = Boolean(area)
    setEdge(area)
  }

  function onPointerUp(event: PointerEvent<HTMLDivElement>) {
    holdingEdge.current = false
    setEdge(gutterAt(event))
  }

  function onPointerCancel() {
    holdingEdge.current = false
    setEdge(null)
  }

  function onScroll(event: UIEvent<HTMLDivElement>) {
    const area = event.target
    if (!(area instanceof HTMLElement) || !area.classList.contains('app-scroll') || area.scrollHeight <= area.clientHeight) return
    window.clearTimeout(timers.get(area))
    area.dataset.scrolling = ''
    timers.set(area, window.setTimeout(() => {
      delete area.dataset.scrolling
      timers.delete(area)
    }, 900))
  }

  return <div className="app-window" onScrollCapture={onScroll}
    onPointerMoveCapture={onPointerMove} onPointerDownCapture={onPointerDown}
    onPointerUpCapture={onPointerUp} onPointerCancel={onPointerCancel}
    onPointerLeave={() => { if (!holdingEdge.current) setEdge(null) }}>
    <HelpTooltipProvider>{children}</HelpTooltipProvider>
  </div>
}

export function Steps({ active }: { active: number }) {
  return <aside className="sidebar"><nav aria-label="Registration steps"><ol>
    {stepNames.map((name, i) => <li key={name} aria-current={i === active ? 'step' : undefined} className={i < active ? 'done' : i === active ? 'current' : ''}>
      <span className="step-marker" aria-hidden="true">{i < active && <Check size={15} />}</span>
      <span>{name === 'Run' ? 'Review and Run' : name}{i < active && <span className="sr-only">, complete</span>}</span>
    </li>)}
  </ol></nav></aside>
}

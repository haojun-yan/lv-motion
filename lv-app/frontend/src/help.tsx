import { createContext, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type HTMLAttributes, type ReactNode } from 'react'

type Point = { x: number; y: number }
type Hint = { id: string; target: HTMLElement; content: ReactNode; pointer?: Point }
type ActiveHint = Hint & { revealed: boolean }
type HelpTarget = Pick<HTMLAttributes<HTMLElement>, 'aria-describedby' | 'onPointerEnter' | 'onPointerMove' | 'onPointerLeave' |
  'onPointerDown' | 'onFocus' | 'onBlur' | 'onKeyDown'>

type HelpTooltipProps = { children: ReactNode } & (
  { label: ReactNode } | { renderTrigger: (descriptionId: string) => ReactNode } |
  { renderTarget: (target: HelpTarget) => ReactNode }
)

type HelpActions = {
  show: (hint: Hint) => void
  move: (id: string, pointer: Point) => void
  keepOpen: () => void
  leave: (id: string) => void
  dismiss: (id?: string, keyboardOnly?: boolean) => void
}
const HelpContext = createContext<{ actions: HelpActions; cardId?: string } | null>(null)
const revealDelay = 350
const leaveDelay = 160
const viewportEdge = 8

function place(element: HTMLElement, x: number, y: number) {
  const { clientWidth, clientHeight } = document.documentElement
  element.style.left = `${Math.max(viewportEdge, Math.min(x, clientWidth - element.offsetWidth - viewportEdge))}px`
  element.style.top = `${Math.max(viewportEdge, Math.min(y, clientHeight - element.offsetHeight - viewportEdge))}px`
}

export function HelpTooltipProvider({ children }: { children: ReactNode }) {
  const [active, setActive] = useState<ActiveHint | null>(null)
  const cardRef = useRef<HTMLSpanElement>(null)
  const exit = useRef<number | undefined>(undefined)
  const actions = useMemo<HelpActions>(() => {
    const keepOpen = () => window.clearTimeout(exit.current)
    const dismiss: HelpActions['dismiss'] = (id, keyboardOnly = false) =>
      setActive(current => current && (!id || id === current.id) && (!keyboardOnly || !current.pointer) ? null : current)
    return {
      show(hint) {
        keepOpen()
        setActive(current => current?.id === hint.id && !!current.pointer === !!hint.pointer
          ? current : { ...hint, revealed: false })
      },
      move(id, pointer) {
        setActive(current => current?.id === id && current.pointer && !current.revealed ? { ...current, pointer } : current)
      },
      keepOpen,
      leave(id) {
        keepOpen()
        setActive(current => current?.id === id && current.pointer && !current.revealed ? null : current)
        exit.current = window.setTimeout(() => {
          setActive(current => current?.id === id && current.pointer ? null : current)
        }, leaveDelay)
      },
      dismiss,
    }
  }, [])

  const waitingId = active?.revealed ? undefined : active?.id
  useEffect(() => {
    if (!waitingId) return
    const timer = window.setTimeout(() => {
      setActive(current => current?.id === waitingId ? { ...current, revealed: true } : current)
    }, revealDelay)
    return () => window.clearTimeout(timer)
  }, [waitingId])
  useEffect(() => () => actions.keepOpen(), [actions])

  useLayoutEffect(() => {
    if (!active) return
    const { id, target, pointer } = active
    function position() {
      const card = cardRef.current
      if (!card) return
      const rect = target.getBoundingClientRect()
      const height = document.documentElement.clientHeight
      const width = document.documentElement.clientWidth
      if (!rect.width || !rect.height || rect.top >= height || rect.bottom <= 0 || rect.left >= width || rect.right <= 0) {
        actions.dismiss(id)
        return
      }
      const below = pointer ? pointer.y + 16 : rect.bottom + viewportEdge
      const above = (pointer?.y ?? rect.top) - viewportEdge - card.offsetHeight
      const y = below + card.offsetHeight <= height - viewportEdge ? below : above
      place(card, pointer ? pointer.x + 12 : rect.left, y)
    }
    const onScroll = (event: Event) => {
      if (event.target === cardRef.current) return
      if (pointer) actions.dismiss(id)
      else position()
    }
    position()
    window.addEventListener('scroll', onScroll, true)
    window.addEventListener('resize', position)
    return () => {
      window.removeEventListener('scroll', onScroll, true)
      window.removeEventListener('resize', position)
    }
  }, [active, actions])

  const activeId = active?.id
  useEffect(() => {
    if (!activeId) return
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') actions.dismiss(activeId)
    }
    const blur = () => actions.dismiss(activeId)
    document.addEventListener('keydown', escape)
    window.addEventListener('blur', blur)
    return () => {
      document.removeEventListener('keydown', escape)
      window.removeEventListener('blur', blur)
    }
  }, [activeId, actions])

  const cardId = active?.revealed ? active.id : undefined
  const context = useMemo(() => ({ actions, cardId }), [actions, cardId])
  return <HelpContext.Provider value={context}>
    {children}
    {cardId && <span className={`tooltip-card app-scroll${active?.pointer ? '' : ' keyboard-tooltip'}`} id={cardId} role="tooltip" ref={cardRef}
      onPointerEnter={actions.keepOpen} onPointerLeave={() => actions.leave(cardId)}>{active?.content}</span>}
  </HelpContext.Provider>
}

export function HelpTooltip(props: HelpTooltipProps) {
  const id = useId()
  const context = useContext(HelpContext)
  const actions = context?.actions
  useEffect(() => () => actions?.dismiss(id), [actions, id])

  const handlers: HelpTarget = {
    'aria-describedby': id,
    onPointerEnter: event => {
      if (event.pointerType === 'touch') return
      actions?.show({ id, target: event.currentTarget, pointer: { x: event.clientX, y: event.clientY }, content: props.children })
    },
    onPointerMove: event => actions?.move(id, { x: event.clientX, y: event.clientY }),
    onPointerLeave: () => actions?.leave(id),
    onPointerDown: () => actions?.dismiss(id),
    onFocus: event => {
      if (event.target.matches(':focus-visible')) actions?.show({ id, target: event.target, content: props.children })
    },
    onBlur: () => actions?.dismiss(id, true),
    onKeyDown: event => {
      if (event.key === 'Enter' || event.key === ' ') actions?.dismiss(id)
    },
  }
  const { 'aria-describedby': descriptionId, ...targetEvents } = handlers
  return <>
    {'renderTarget' in props ? props.renderTarget(handlers) :
      <span className="help-tooltip" {...targetEvents}>
        {'renderTrigger' in props ? props.renderTrigger(id) :
          <span className="help-tooltip-label" tabIndex={0} aria-describedby={descriptionId}>{props.label}</span>}
      </span>}
    {context?.cardId !== id && <span id={id} hidden>{props.children}</span>}
  </>
}

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { ChevronDown, type LucideIcon } from 'lucide-react'

/**
 * A toolbar button that opens a small panel of controls under itself, over
 * the content (a disclosure, not a menu: what it holds are fields and
 * toggles, in ordinary tab order). Escape closes it and gives focus back to
 * the button; a press outside, or focus moving on, closes it too, so an open
 * panel never covers what has the focus (WCAG 2.2 SC 2.4.11). On a phone it
 * takes the toolbar's width. `children` may be a function that gets `close`,
 * for an action that ends the panel's work.
 */
export function ToolbarPanel({ label, name, icon: Icon, badge, width, children }: {
  label: string
  /** The button's accessible name when the badge adds to it ("Filters, 2 active filters"). */
  name?: string
  icon: LucideIcon
  badge?: ReactNode
  /** The panel's width from the `sm` breakpoint up, as a class. */
  width: string
  children: ReactNode | ((close: () => void) => ReactNode)
}) {
  const id = useId()
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const buttonRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!open) return
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', onPointerDown)
    return () => document.removeEventListener('pointerdown', onPointerDown)
  }, [open])

  const close = useCallback(() => {
    setOpen(false)
    buttonRef.current?.focus()
  }, [])

  return (
    <div ref={rootRef} className="sm:relative"
      onKeyDown={event => {
        if (event.key !== 'Escape' || !open) return
        event.stopPropagation()
        close()
      }}
      onBlur={event => {
        // No related target: the focused control was removed, or the window lost focus.
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false)
      }}>
      <button ref={buttonRef} type="button" aria-expanded={open} aria-controls={open ? id : undefined} aria-label={name}
        onClick={() => setOpen(value => !value)}
        className={`btn-tool border border-border-strong ${open || badge ? 'btn-tool-on' : ''}`}>
        <Icon size={13} aria-hidden="true" />
        {label}
        {badge}
        <ChevronDown size={12} aria-hidden="true" />
      </button>
      {open && (
        <div id={id} role="region" aria-label={label}
          className={`absolute inset-x-3 top-full z-30 mt-1 max-h-[28rem] space-y-4 overflow-y-auto rounded-lg border border-border bg-surface-raised p-4 shadow-raised sm:left-auto sm:right-0 ${width}`}>
          {typeof children === 'function' ? children(close) : children}
        </div>
      )}
    </div>
  )
}

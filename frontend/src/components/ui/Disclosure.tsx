import { useId, useState, type ReactNode } from 'react'
import { ChevronRight, type LucideIcon } from 'lucide-react'

/**
 * A form or a block of settings kept closed until it is wanted (Atlassian's
 * progressive disclosure): a button with `aria-expanded` that names what it
 * opens, and the region it controls. Closed, the content is not rendered, so
 * a long policy or an "add…" form no longer pushes the page's work down.
 * Uncontrolled with `defaultOpen`, or controlled with `open` and `onOpenChange`.
 */
export function Disclosure({
  summary, description, icon: Icon, children, defaultOpen = false, open: controlled, onOpenChange, actions, variant = 'card', className = '',
}: {
  summary: ReactNode
  description?: ReactNode
  icon?: LucideIcon
  children: ReactNode
  defaultOpen?: boolean
  open?: boolean
  onOpenChange?: (open: boolean) => void
  /** Shown beside the summary whether open or not (a count, a status). */
  actions?: ReactNode
  /** `card`: its own bordered surface; `inline`: a quiet toggle inside another surface. */
  variant?: 'card' | 'inline'
  className?: string
}) {
  const id = useId()
  const [own, setOwn] = useState(defaultOpen)
  const open = controlled ?? own
  const toggle = () => {
    if (controlled === undefined) setOwn(!open)
    onOpenChange?.(!open)
  }
  const card = variant === 'card'
  return (
    <div className={`${card ? 'rounded-lg border border-border bg-surface' : ''} ${className}`.trim()}>
      <div className={`flex items-center gap-2 ${card ? 'px-4 py-3' : ''}`}>
        <button type="button" aria-expanded={open} aria-controls={open ? `${id}-panel` : undefined} onClick={toggle}
          className="group flex min-w-0 flex-1 items-start gap-2 rounded-md text-left focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-offset-2 focus-visible:ring-offset-canvas">
          <ChevronRight size={16} aria-hidden="true"
            className={`mt-0.5 shrink-0 text-fg-muted transition-transform motion-reduce:transition-none ${open ? 'rotate-90' : ''}`} />
          {Icon && <Icon size={16} aria-hidden="true" className="mt-0.5 shrink-0 text-fg-muted" />}
          <span className="min-w-0">
            <span className="block text-sm font-semibold text-fg group-hover:text-accent">{summary}</span>
            {description && <span className="mt-0.5 block text-xs font-normal text-fg-muted">{description}</span>}
          </span>
        </button>
        {actions && <div className="flex shrink-0 items-center gap-1.5">{actions}</div>}
      </div>
      {open && (
        <div id={`${id}-panel`} role="region" aria-label={typeof summary === 'string' ? summary : undefined}
          className={card ? 'border-t border-border px-4 py-4' : 'pt-3'}>
          {children}
        </div>
      )}
    </div>
  )
}

import type { ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'
import { Disclosure } from './Disclosure'

/**
 * A panel with nothing in it, as one line: its name and that it is empty.
 * With `children` (the form that would fill it, a note) the line opens them;
 * a full-height panel is for content, never for its absence.
 */
export function EmptyPanel({ title, note, icon: Icon, children }: {
  title: string
  note: ReactNode
  icon?: LucideIcon
  children?: ReactNode
}) {
  const said = <span className="text-xs text-fg-muted">{note}</span>
  return (
    <section aria-label={title} className="panel px-3 py-2.5">
      {children
        ? <Disclosure variant="inline" icon={Icon} summary={title} actions={said}>{children}</Disclosure>
        : (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
            {Icon && <Icon size={14} aria-hidden="true" className="shrink-0 text-fg-muted" />}
            <h2 className="text-sm font-semibold text-fg">{title}</h2>
            <span className="ml-auto">{said}</span>
          </div>
        )}
    </section>
  )
}

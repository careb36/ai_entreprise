import { useId, type ReactNode } from 'react'

const PADDING = { none: '', sm: 'p-3', md: 'p-4' } as const

/**
 * The one surface for a group of content: the surface colour, a quiet
 * border, an 8px radius. `claim` draws it dashed, for what an agent or a
 * producer reported (an observation stays solid, docs/contexts/frontend.md);
 * `interactive` gives it a hover for a card that is itself a link target.
 * With a `title` it is a `<section>` named by its header, with actions on the
 * right; without one it is a plain container (`as` picks the element).
 */
export function Card({
  title, description, actions, children, variant = 'default', padding = 'md', as: Tag = 'div', className = '', headingLevel = 2,
}: {
  title?: ReactNode
  description?: ReactNode
  actions?: ReactNode
  children?: ReactNode
  variant?: 'default' | 'claim' | 'interactive'
  padding?: keyof typeof PADDING
  as?: 'div' | 'article' | 'li' | 'section'
  className?: string
  headingLevel?: 2 | 3
}) {
  const headingId = useId()
  const surface = variant === 'claim'
    ? 'border-dashed border-border-strong/60'
    : variant === 'interactive' ? 'border-border transition-colors hover:border-border-strong hover:bg-surface-hover motion-reduce:transition-none' : 'border-border'
  const box = `rounded-lg border bg-surface ${surface} ${className}`.trim()
  if (!title) return <Tag className={`${box} ${PADDING[padding]}`.trim()}>{children}</Tag>
  const Heading = headingLevel === 3 ? 'h3' : 'h2'
  return (
    <section aria-labelledby={headingId} className={box}>
      <header className="flex flex-wrap items-start gap-2 border-b border-border px-4 py-3">
        <div className="min-w-0 flex-1">
          <Heading id={headingId} className="text-sm font-semibold text-fg">{title}</Heading>
          {description && <p className="mt-0.5 text-xs text-fg-muted">{description}</p>}
        </div>
        {actions && <div className="flex shrink-0 flex-wrap items-center gap-1.5">{actions}</div>}
      </header>
      {children !== undefined && <div className={PADDING[padding]}>{children}</div>}
    </section>
  )
}

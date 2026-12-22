import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Ban, Circle, CircleCheck, CirclePlay, CircleX, Eye, Flag, type LucideIcon,
} from 'lucide-react'
import { statusLook, type StatusLook, type StatusTone } from './StatusBadge'
import { SPRINT_STATUS_LOOK } from './SprintStatusBadge'
import { TICKET_STATUS_LOOK } from './TicketStatusBadge'

export type BadgeTone = Exclude<StatusTone, 'brand'> | 'accent'

// Subtle: the tone's text on its tinted background (Atlassian's subtle
// lozenge); bold: white on the tone's fill, for the one status that must stand out.
const SUBTLE: Record<BadgeTone, string> = {
  neutral: 'border-border bg-neutral-subtle text-fg-muted',
  info: 'border-info/30 bg-info-subtle text-info',
  success: 'border-success/30 bg-success-subtle text-success',
  warning: 'border-warning/30 bg-warning-subtle text-warning',
  danger: 'border-danger/30 bg-danger-subtle text-danger',
  accent: 'border-accent/30 bg-accent-subtle text-accent',
}
const BOLD: Record<BadgeTone, string> = {
  neutral: 'border-transparent bg-neutral-emphasis text-fg-on-emphasis',
  info: 'border-transparent bg-info-emphasis text-fg-on-emphasis',
  success: 'border-transparent bg-success-emphasis text-fg-on-emphasis',
  warning: 'border-transparent bg-warning-emphasis text-fg-on-emphasis',
  danger: 'border-transparent bg-danger-emphasis text-fg-on-emphasis',
  accent: 'border-transparent bg-accent-emphasis text-fg-on-emphasis',
}

/** The tone of the older `StatusTone` vocabulary: `brand` is the accent. */
export function badgeTone(tone: StatusTone | BadgeTone): BadgeTone {
  return tone === 'brand' ? 'accent' : tone
}

/**
 * A lozenge: a short word, an optional icon, a semantic tone. The tone only
 * repeats what the word says, so a status is never colour alone.
 */
export function Badge({ tone = 'neutral', variant = 'subtle', icon: Icon, children, className = '' }: {
  tone?: StatusTone | BadgeTone
  variant?: 'subtle' | 'bold'
  icon?: LucideIcon
  children: ReactNode
  className?: string
}) {
  const shade = (variant === 'bold' ? BOLD : SUBTLE)[badgeTone(tone)]
  return (
    <span className={`inline-flex w-fit max-w-full items-center gap-1 whitespace-nowrap rounded border px-1.5 text-xs font-medium leading-5 ${shade} ${className}`}>
      {Icon && <Icon size={12} aria-hidden="true" className="shrink-0" />}
      <span className="truncate">{children}</span>
    </span>
  )
}

/** Each task status as an icon and a tone; the word comes from `kanban.status.*`. */
export const TASK_STATUS_LOOK: Record<string, StatusLook> = {
  todo: { icon: Circle, tone: 'neutral' },
  in_progress: { icon: CirclePlay, tone: 'brand' },
  in_review: { icon: Eye, tone: 'warning' },
  done: { icon: CircleCheck, tone: 'success' },
  blocked: { icon: Ban, tone: 'danger' },
  discarded: { icon: CircleX, tone: 'neutral' },
}

/** Each priority as a flag and a tone; the word comes from `kanbanBoard.priority.*`. */
export const PRIORITY_LOOK: Record<string, StatusLook> = {
  critical: { icon: Flag, tone: 'danger' },
  high: { icon: Flag, tone: 'warning' },
  medium: { icon: Flag, tone: 'info' },
  low: { icon: Flag, tone: 'neutral' },
}

export type StatusVocabulary = 'task' | 'priority' | 'sprint' | 'ticket'

const VOCABULARIES: Record<StatusVocabulary, { looks: Record<string, StatusLook>; key: (value: string) => string }> = {
  task: { looks: TASK_STATUS_LOOK, key: value => `kanban.status.${value}` },
  priority: { looks: PRIORITY_LOOK, key: value => `kanbanBoard.priority.${value}` },
  sprint: { looks: SPRINT_STATUS_LOOK, key: value => `dashboard.status.${value}` },
  ticket: { looks: TICKET_STATUS_LOOK, key: value => `support.status.${value}` },
}

/** A stored value made readable when no translation names it: `needs_split` reads "Needs split". */
export function humanize(value: string): string {
  const words = value.replace(/[_-]+/g, ' ').trim()
  return words ? words[0].toUpperCase() + words.slice(1) : value
}

/**
 * A stored status as a person reads it: its icon, its tone and its word from
 * one central map per vocabulary (task, priority, sprint, ticket). A value the
 * map does not know shows the neutral dashed icon and the value made readable,
 * never a raw `snake_case` code.
 */
export function StatusLabel({ vocabulary, value, variant }: {
  vocabulary: StatusVocabulary
  value: string
  variant?: 'subtle' | 'bold'
}) {
  const { t } = useTranslation()
  const { looks, key } = VOCABULARIES[vocabulary]
  const look = statusLook(looks, value)
  return (
    <Badge tone={look.tone} icon={look.icon} variant={variant}>
      {t(key(value), { defaultValue: humanize(value) })}
    </Badge>
  )
}

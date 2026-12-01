import { CircleDashed, type LucideIcon } from 'lucide-react'

export type StatusTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger' | 'brand'

/** How one value of a status vocabulary looks: its icon and its tone (the word is the caller's). */
export type StatusLook = { icon: LucideIcon; tone: StatusTone }

const UNKNOWN_LOOK: StatusLook = { icon: CircleDashed, tone: 'neutral' }

/** The look of `status` in `looks`, or the neutral dashed icon for a value the map does not know. */
export function statusLook(looks: Record<string, StatusLook>, status: string): StatusLook {
  return looks[status] ?? UNKNOWN_LOOK
}

// The same token tones as `Badge` (Badge.tsx imports this module's
// `statusLook`, so the tones are repeated here rather than imported back).
const TONES: Record<StatusTone, string> = {
  neutral: 'border-border bg-neutral-subtle text-fg-muted',
  info: 'border-info/30 bg-info-subtle text-info',
  success: 'border-success/30 bg-success-subtle text-success',
  warning: 'border-warning/30 bg-warning-subtle text-warning',
  danger: 'border-danger/30 bg-danger-subtle text-danger',
  brand: 'border-accent/30 bg-accent-subtle text-accent',
}

/**
 * A status as an icon and a word, never as colour alone: the tone only
 * repeats what the icon and the label already say. Named apart from the
 * shell's service-health button (`components/shell/StatusPill.tsx`).
 */
export function StatusBadge({ icon: Icon, label, tone = 'neutral' }: {
  icon: LucideIcon
  label: string
  tone?: StatusTone
}) {
  return (
    <span className={`status-badge ${TONES[tone]}`}>
      <Icon size={12} aria-hidden="true" className="flex-shrink-0" />
      {label}
    </span>
  )
}

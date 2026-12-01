import { useTranslation } from 'react-i18next'
import { AlertCircle, CheckCircle2, Clock3, HelpCircle } from 'lucide-react'
import type { AgentRunStatus } from '../services/api'

// The design system's status tones (styles/tokens.css): "Unverifiable" is
// neutral with a question mark, no longer a violet outside the system (issue #793).
export const VERDICT_PRESENTATION: Record<AgentRunStatus, { className: string; Icon: typeof CheckCircle2 }> = {
  verified: { className: 'text-success bg-success-subtle border-success/30', Icon: CheckCircle2 },
  refuted: { className: 'text-danger bg-danger-subtle border-danger/30', Icon: AlertCircle },
  unverifiable: { className: 'text-fg-muted bg-neutral-subtle border-border-strong', Icon: HelpCircle },
  ingested: { className: 'text-warning bg-warning-subtle border-warning/30', Icon: Clock3 },
}

const SIZES = {
  compact: { box: 'gap-1 px-1.5 py-0.5 text-xs', icon: 12 },
  default: { box: 'gap-1.5 px-2.5 py-1 text-xs', icon: 14 },
  large: { box: 'gap-2 px-3 py-1.5 text-base', icon: 16 },
} as const

/** The verdict badge used by every evidence surface (list, detail, task, board). */
export function Verdict({ status, compact = false, size }: {
  status: AgentRunStatus
  compact?: boolean
  /** `large`: the run page's headline verdict. */
  size?: keyof typeof SIZES
}) {
  const { t } = useTranslation()
  const { className, Icon } = VERDICT_PRESENTATION[status]
  const look = SIZES[size ?? (compact ? 'compact' : 'default')]
  return (
    <span
      data-testid={`verdict-${status}`}
      className={`inline-flex items-center rounded-full border font-semibold ${look.box} ${className}`}
    >
      <Icon data-testid={`verdict-icon-${status}`} size={look.icon} aria-hidden="true" />
      {t(`evidence.verdict.${status}`)}
    </span>
  )
}

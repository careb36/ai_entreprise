import { useTranslation } from 'react-i18next'
import { AlertCircle, CheckCircle2, HelpCircle, UserRound } from 'lucide-react'
import type { AgentRunStatus, VerificationCheck } from '../../services/api'
import { Verdict } from '../../components/Verdict'
import { Badge, MachineName, type BadgeTone } from '../../components/ui'
import { checksBySeverity, outcomeCounts } from '../../lib/verificationDiff'

/** A check's outcome looks like the verdict it leads to: an icon and a word, never the colour alone. */
const OUTCOME_LOOK: Record<string, { tone: BadgeTone; icon: typeof CheckCircle2 }> = {
  pass: { tone: 'success', icon: CheckCircle2 },
  refuted: { tone: 'danger', icon: AlertCircle },
  unverifiable: { tone: 'neutral', icon: HelpCircle },
}

export function CheckOutcome({ outcome }: { outcome: string }) {
  const { t } = useTranslation()
  const look = OUTCOME_LOOK[outcome] ?? OUTCOME_LOOK.unverifiable
  return (
    <span data-testid={`check-outcome-${outcome}`} className="inline-flex">
      <Badge tone={look.tone} icon={look.icon}>{t(`evidence.checkOutcome.${outcome}`, { defaultValue: outcome })}</Badge>
    </span>
  )
}

/** "2 refuted · 1 unverifiable · 4 pass": the checks behind a verdict, counted. */
export function OutcomeCounts({ checks }: { checks: readonly VerificationCheck[] }) {
  const { t } = useTranslation()
  return (
    <span className="text-sm text-fg-muted tabular-nums">
      {outcomeCounts(checks)
        .map(({ outcome, count }) => t(`evidence.outcomeCount.${outcome}`, { count, defaultValue: `${count} ${outcome}` }))
        .join(' · ')}
    </span>
  )
}

/**
 * The page's headline (issue #793, phase 6): the verdict large, what it rests
 * on (the checks counted) and when it was observed. Before, the verdict was a
 * small badge at the right while the run's cost came first.
 */
export function VerdictSummary({ verdict, checks, observedAt }: {
  verdict: AgentRunStatus
  checks: readonly VerificationCheck[]
  observedAt?: string
}) {
  const { t, i18n } = useTranslation()
  return (
    <section aria-label={t('evidence.verdictSummary')} className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border border-border bg-surface px-4 py-3">
      <Verdict status={verdict} size="large" />
      <div className="min-w-0 space-y-0.5">
        {checks.length > 0
          ? <p><OutcomeCounts checks={checks} /></p>
          : <p className="text-sm text-fg-muted">{t('evidence.noChecksYet')}</p>}
        <p className="text-xs text-fg-subtle">
          {observedAt
            ? t('evidence.observedBy', { when: new Date(observedAt).toLocaleString(i18n.language) })
            : t('evidence.notVerifiedYet')}
        </p>
      </div>
    </section>
  )
}

/** The Verifier's checks, refuted first, each named in words with its raw name beside it as code. */
export function CheckList({ checks }: { checks: readonly VerificationCheck[] }) {
  const { t } = useTranslation()
  return (
    <ul className="data-list">
      {checksBySeverity(checks).map((check, index) => (
        <li key={`${check.name}-${index}`} className="data-row">
          <div className="mb-1 flex flex-wrap items-center gap-2">
            <MachineName vocabulary="check" name={check.name} className="text-sm font-semibold text-fg" />
            <CheckOutcome outcome={check.outcome} />
            {check.basis === 'supplied' && <Badge tone="warning" icon={UserRound}>{t('evidence.suppliedCheck')}</Badge>}
          </div>
          <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-fg-muted">
            {check.name === 'observed_by_platform' && check.cause
              ? t(`evidence.notObserved.${check.cause}`, { defaultValue: check.observation }) : check.observation}
          </p>
          <UnknownOutcomes check={check} />
        </li>
      ))}
    </ul>
  )
}

/**
 * The MCP calls of a `tools_used` check that were sent and got no answer
 * (issue #934): the tool may have run, and the backend did not retry it.
 */
function UnknownOutcomes({ check }: { check: VerificationCheck }) {
  const { t } = useTranslation()
  const unknown = (check.calls ?? []).filter(call => call.outcome === 'unknown')
  if (unknown.length === 0) return null
  return (
    <ul className="mt-1 flex flex-wrap gap-1" data-testid="tool-outcome-unknown">
      {unknown.map((call, index) => (
        <li key={`${call.server}.${call.tool}-${index}`}>
          <Badge tone="warning" icon={HelpCircle}>{t('evidence.outcomeUnknown', { tool: `${call.server}.${call.tool}` })}</Badge>
        </li>
      ))}
    </ul>
  )
}

import { useTranslation } from 'react-i18next'
import { AlertCircle, CheckCircle2, HelpCircle, UserRound } from 'lucide-react'
import type { AgentRunStatus, VerificationCheck } from '../../services/api'
import { Verdict } from '../../components/Verdict'
import { Badge, Disclosure, MachineName, useMachineLabel, type BadgeTone } from '../../components/ui'
import { groupChecks } from '../../lib/checkGroups'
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

/** The names of the checks behind a part of the verdict, in words. */
function WhyLine({ kind, checks }: { kind: 'refuted' | 'unverifiable' | 'noted'; checks: readonly VerificationCheck[] }) {
  const { t } = useTranslation()
  const label = useMachineLabel()
  if (checks.length === 0) return null
  return (
    <p className={`break-words text-sm ${kind === 'refuted' ? 'font-medium text-fg' : 'text-fg-muted'}`}>
      {t(`evidence.why.${kind}`, { checks: checks.map(check => label('check', check.name)).join(', ') })}
    </p>
  )
}

/**
 * The page's headline: the verdict large, why (the checks that refuted it,
 * those that could not be checked and the passes with something to read, by
 * name), what it rests on and when it was observed.
 */
export function VerdictSummary({ verdict, checks, observedAt }: {
  verdict: AgentRunStatus
  checks: readonly VerificationCheck[]
  observedAt?: string
}) {
  const { t, i18n } = useTranslation()
  const { open, noted } = groupChecks(checks)
  const refuted = open.filter(check => check.outcome === 'refuted')
  return (
    <section aria-label={t('evidence.verdictSummary')} className="flex flex-wrap items-start gap-x-4 gap-y-2 rounded-lg border border-border bg-surface px-4 py-3">
      <Verdict status={verdict} size="large" />
      <div className="min-w-0 flex-1 basis-64 space-y-0.5">
        <WhyLine kind="refuted" checks={refuted} />
        <WhyLine kind="unverifiable" checks={open.filter(check => check.outcome !== 'refuted')} />
        <WhyLine kind="noted" checks={noted} />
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

/** One check: its name in words, the outcome always at the right, the raw name and what was seen under it. */
function CheckRow({ check }: { check: VerificationCheck }) {
  const { t } = useTranslation()
  return (
    <li className="data-row">
      <div className="flex items-start gap-2">
        <MachineName vocabulary="check" name={check.name} className="flex-1 text-sm font-semibold text-fg" />
        <span className="flex shrink-0 flex-col items-end gap-1">
          <CheckOutcome outcome={check.outcome} />
          {check.basis === 'supplied' && <Badge tone="warning" icon={UserRound}>{t('evidence.suppliedCheck')}</Badge>}
        </span>
      </div>
      <p className="mt-1 whitespace-pre-wrap break-words text-sm text-fg-muted">
        {check.name === 'observed_by_platform' && check.cause
          ? t(`evidence.notObserved.${check.cause}`, { defaultValue: check.observation }) : check.observation}
      </p>
      <UnknownOutcomes check={check} />
    </li>
  )
}

/**
 * The Verifier's checks in the order a person needs them: what was refuted or
 * could not be checked, open; the passes that carry something to read, open
 * under their own heading; the plain passes folded behind their count
 * (`lib/checkGroups.ts`).
 */
export function CheckList({ checks }: { checks: readonly VerificationCheck[] }) {
  const { t } = useTranslation()
  const { open, noted, passed } = groupChecks(checks)
  const rows = (group: readonly VerificationCheck[]) =>
    group.map((check, index) => <CheckRow key={`${check.name}-${index}`} check={check} />)
  return (
    <div className="divide-y divide-border">
      {open.length > 0 && <ul className="data-list">{rows(checksBySeverity(open))}</ul>}
      {noted.length > 0 && (
        <div>
          <h4 className="px-3 pt-2.5 text-xs font-semibold text-fg-muted">{t('evidence.group.noted')}</h4>
          <ul className="data-list">{rows(noted)}</ul>
        </div>
      )}
      {passed.length > 0 && (
        <Disclosure variant="inline" icon={CheckCircle2} className="px-3 py-2.5"
          summary={t('evidence.group.passed', { count: passed.length })}>
          <ul className="data-list -mx-3 -mb-2.5 border-t border-border">{rows(passed)}</ul>
        </Disclosure>
      )}
    </div>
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

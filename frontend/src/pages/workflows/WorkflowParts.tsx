import { useTranslation } from 'react-i18next'
import { Archive, CircleCheck, FilePen, Lock, RotateCcw, ShieldAlert, ShieldCheck, X } from 'lucide-react'
import { errorDetail } from '../../services/api'
import {
  workflowRefusal, type Refusal, type WorkflowGraph, type WorkflowStatus, type WorkflowValidation,
  type WorkflowVersion,
} from '../../services/workflows'
import { StatusBadge, type StatusLook } from '../../components/ui'

/** A version's status as an icon and a word, never the colour alone. */
export const STATUS_LOOK: Record<WorkflowStatus, StatusLook> = {
  draft: { icon: FilePen, tone: 'info' },
  active: { icon: CircleCheck, tone: 'success' },
  retired: { icon: Archive, tone: 'neutral' },
  rejected: { icon: X, tone: 'neutral' },
  reverted: { icon: RotateCcw, tone: 'warning' },
}

const RESULT_TONE = { kept: 'success', reverted: 'warning', flagged: 'danger', unmeasured: 'neutral', restored: 'info' } as const
const NUMBERS = [
  ['rework_per_task', 'rework'],
  ['blocked_rate', 'blocked'],
  ['first_attempt_rate', 'firstAttempt'],
] as const

/**
 * A work version's measurement (slice 6): the baseline fixed at activation
 * beside the pinned tasks' numbers, and what the platform decided. Every
 * number and result is the server's.
 */
export function WorkflowMeasurement({ version }: { version: WorkflowVersion }) {
  const { t } = useTranslation()
  const { baseline, measurement, result } = version
  if (!baseline) return null
  return (
    <section className="space-y-0.5 text-xs" aria-label={t('workflows.measure.title')}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-fg">{t('workflows.measure.title')}</span>
        {result
          ? <StatusBadge icon={result === 'reverted' ? RotateCcw : CircleCheck} tone={RESULT_TONE[result] ?? 'neutral'}
            label={t(`workflows.measure.result.${result}`, { defaultValue: result })} />
          : measurement && <span className="text-fg-muted">
            {t('workflows.measure.measuring', { sprints: measurement.sprints, window: measurement.window })}</span>}
      </div>
      <p className="text-fg-muted">{t('workflows.measure.help')}</p>
      {measurement && (
        <ul className="list-none text-fg-muted">
          {NUMBERS.map(([key, label]) => (
            <li key={key}>{t('workflows.measure.number', {
              label: t(`workflows.measure.${label}`), baseline: baseline[key], measured: measurement[key],
            })}</li>
          ))}
          <li>{t('workflows.measure.tasks', { baseline: baseline.tasks, measured: measurement.tasks, min: measurement.min_tasks })}</li>
        </ul>
      )}
      {measurement?.reasons && measurement.reasons.length > 0 && (
        <p className="break-words text-fg-muted">{t('workflows.measure.reasonsLabel')}: {measurement.reasons.join('; ')}</p>
      )}
    </section>
  )
}

/**
 * A draft the ScrumMaster proposed (slice 6): who, the agent's reason labelled
 * as its claim, and apart from it what the platform recorded. Only an Owner
 * activates it; the buttons are the page's own.
 */
export function WorkflowProposal({ version }: { version: WorkflowVersion }) {
  const { t } = useTranslation()
  if (!version.proposed_by) return null
  const evidence = version.proposal_evidence ?? {}
  const numbers = Object.entries(evidence.retrospective ?? {}).map(([k, v]) => `${k} ${v}`).join(', ')
  return (
    <section className="space-y-0.5 text-xs" aria-label={t('workflows.proposal.title', { who: version.proposed_by })}>
      <p className="font-medium text-fg">
        {t('workflows.proposal.title', { who: version.proposed_by })}
        {evidence.sprint_id != null && <>{' · '}{t('workflows.proposal.sprint', { id: evidence.sprint_id })}</>}
        {evidence.revises_version != null && <>{' · '}{t('workflows.proposal.revises', { version: evidence.revises_version })}</>}
      </p>
      <p className="text-fg-muted">{t('workflows.proposal.help')}</p>
      {version.proposal_claim && (
        <p className="break-words text-fg-muted">{t('workflows.proposal.claimLabel')}: {version.proposal_claim}</p>
      )}
      {numbers && <p className="break-words text-fg-muted">{t('workflows.proposal.numbers', { numbers })}</p>}
    </section>
  )
}

// The step types no definition may remove (`verify`) and the implicit terminal guard.
const LOCKED_TYPES = new Set(['verify'])
const GUARD_KEY = 'close'

export function StatusOf({ status }: { status: WorkflowStatus }) {
  const { t } = useTranslation()
  const look = STATUS_LOOK[status] ?? STATUS_LOOK.retired
  return <StatusBadge icon={look.icon} tone={look.tone} label={t(`workflows.status.${status}`)} />
}

/** The validator's reading as the server gave it: valid, or refused with its reasons. */
export function ValidityOf({ valid }: { valid: boolean }) {
  const { t } = useTranslation()
  return valid
    ? <StatusBadge icon={ShieldCheck} tone="success" label={t('workflows.valid')} />
    : <StatusBadge icon={ShieldAlert} tone="danger" label={t('workflows.refused')} />
}

export function Refusals({ refusals }: { refusals: Refusal[] }) {
  const { t } = useTranslation()
  if (refusals.length === 0) return null
  return (
    <ul className="list-none space-y-0.5 text-xs text-danger" aria-label={t('workflows.refusalsLabel')}>
      {refusals.map((r, i) => (
        <li key={`${r.reason}-${r.step}-${i}`} className="break-words">
          <code className="font-mono">{r.reason}</code>
          {r.step && <> {t('workflows.atStep', { step: r.step })}</>}
          {r.detail && <span className="ml-1">{r.detail}</span>}
        </li>
      ))}
    </ul>
  )
}

/** The validator's full reading on a stored version: refusals, notes and whether its digest still holds. */
export function ValidationReading({ reading }: { reading: WorkflowValidation }) {
  const { t } = useTranslation()
  return (
    <div className="space-y-1 text-xs" role="status">
      <div className="flex flex-wrap items-center gap-2">
        <ValidityOf valid={reading.valid} />
        {!reading.intact && <StatusBadge icon={ShieldAlert} tone="danger" label={t('workflows.digestBroken')} />}
        <span className="text-fg-muted">
          {reading.delivery_tests ? t('workflows.deliveryTestsOn') : t('workflows.deliveryTestsOff')}
        </span>
      </div>
      <Refusals refusals={reading.refusals} />
      {reading.notes.map(n => <p key={n.note} className="text-fg-muted">{n.detail}</p>)}
      {reading.engine && reading.engine.refusals.length > 0 && (
        <div className="space-y-0.5">
          <p className="text-fg-muted">{t('workflows.engineRefusalsLabel')}</p>
          <ul className="list-none space-y-0.5 text-xs text-warning" aria-label={t('workflows.engineRefusalsLabel')}>
            {reading.engine.refusals.map((r, i) => (
              <li key={`${r.reason}-${r.step}-${i}`} className="break-words">
                <code className="font-mono">{r.reason}</code>
                {r.step && <> {t('workflows.atStep', { step: r.step })}</>}
                <span className="ml-1">{r.detail}</span>
                {r.slice != null && <span className="ml-1 text-fg-muted">{t('workflows.engineSlice', { slice: r.slice })}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

/** The steps of a definition in the order written, then the terminal guard no company can place or remove. */
export function GraphSteps({ graph }: { graph: WorkflowGraph }) {
  const { t } = useTranslation()
  // A refused draft is stored as written: show only what reads as a step.
  const steps = Array.isArray(graph.steps) ? graph.steps.filter(s => s !== null && typeof s === 'object') : []
  return (
    <ol className="data-list" aria-label={t('workflows.stepsLabel')}>
      {steps.map((step, i) => (
        <li key={`${String(step.key)}-${i}`} className="data-row flex flex-wrap items-center gap-2 px-3 py-1.5 text-xs">
          <span className="font-medium text-fg">{t(`workflow.type.${String(step.type)}`, { defaultValue: String(step.type) })}</span>
          <code className="chip font-mono">{String(step.key)}</code>
          {LOCKED_TYPES.has(step.type) && (
            <span className="flex items-center gap-0.5 text-fg-muted"><Lock size={11} aria-hidden="true" />{t('workflow.locked')}</span>
          )}
          {Array.isArray(step.after) && step.after.length > 0 && (
            <span className="text-fg-muted">{t('workflows.after', { keys: step.after.join(', ') })}</span>
          )}
        </li>
      ))}
      <li className="data-row flex flex-wrap items-center gap-2 px-3 py-1.5 text-xs">
        <span className="font-medium text-fg">{t('workflow.guard')}</span>
        <code className="chip font-mono">{GUARD_KEY}</code>
        <span className="flex items-center gap-0.5 text-fg-muted"><Lock size={11} aria-hidden="true" />{t('workflow.locked')}</span>
      </li>
      {!steps.some(s => s.type === 'review') && graph.lifecycle === 'work' && (
        <li className="data-row px-3 py-1.5 text-xs text-warning">{t('workflow.noReview')}</li>
      )}
    </ol>
  )
}

/** What the backend said when it refused a change: its reason and, on a 409, the validator's refusals. */
export function ActionError({ error }: { error: unknown }) {
  const { t } = useTranslation()
  const refusal = workflowRefusal(error)
  return (
    <div role="alert" className="alert-error flex-col gap-1 text-xs">
      {refusal
        ? <p>{t(`workflows.reason.${refusal.reason}`, { defaultValue: refusal.detail || refusal.reason })}</p>
        : <p>{t('workflows.actionError', { message: errorDetail(error) })}</p>}
      {refusal?.refusals && <Refusals refusals={refusal.refusals} />}
    </div>
  )
}

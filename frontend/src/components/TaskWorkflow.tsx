import { useId, useState } from 'react'
import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import {
  AlertTriangle, Ban, ChevronDown, ChevronRight, Circle, CircleCheck, CircleDashed, CircleMinus, CirclePlay,
  Hourglass, Lock, MessageSquare, RotateCcw, ShieldCheck, ShieldX, UserCheck, Workflow,
} from 'lucide-react'
import { codedText, errorDetail } from '../services/api'
import {
  useTaskWorkflow, type GuardState, type ProducedItem, type StepState, type TaskWorkflow as Projection,
  type WorkflowGuard, type WorkflowStep,
} from '../services/workflows'
import { ReleaseRuns } from './ReleaseRuns'
import { Badge, LoadError, LoadingRows, Panel, StatusBadge, type StatusLook } from './ui'

const STEP_LOOK: Record<StepState, StatusLook> = {
  pending: { icon: Circle, tone: 'neutral' },
  running: { icon: CirclePlay, tone: 'brand' },
  done: { icon: CircleCheck, tone: 'success' },
  sent_back: { icon: RotateCcw, tone: 'warning' },
  blocked: { icon: Ban, tone: 'danger' },
  waiting: { icon: Hourglass, tone: 'warning' },
  not_needed: { icon: CircleMinus, tone: 'neutral' },
  not_projected: { icon: CircleDashed, tone: 'neutral' },
}

// The implicit terminal guard's key, which no definition may use.
const GUARD_KEY = 'close'

const GUARD_LOOK: Record<GuardState, StatusLook> = {
  closed: { icon: CircleCheck, tone: 'success' },
  closing: { icon: CircleCheck, tone: 'info' },
  waiting: { icon: Hourglass, tone: 'neutral' },
  needs_person: { icon: UserCheck, tone: 'warning' },
  refused: { icon: ShieldX, tone: 'danger' },
  discarded: { icon: Ban, tone: 'neutral' },
}

/**
 * A task's workflow (`GET /v1/tasks/{id}/workflow`, Viewer; docs/WORKFLOWS.md,
 * slice 1): the definition that applies, with nothing configured the built-in,
 * which is today's loop; each step's state in the latest attempt with the run,
 * Verification and events it rests on; the budgets; and the terminal guard's
 * reading with its reasons. What a step produces keeps claims (dashed, a
 * speech mark) apart from observations (solid, a shield). Read when opened,
 * since the guard reads the review stage's hold check.
 */
export function TaskWorkflow({ taskId }: { taskId: number }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const regionId = useId()
  const query = useTaskWorkflow(taskId, open)

  return (
    <Panel
      title={<span className="flex items-center gap-1.5"><Workflow size={13} aria-hidden="true" className="text-fg-muted" />{t('workflow.title')}</span>}
      actions={(
        <button type="button" className="btn-tool" aria-expanded={open} aria-controls={regionId} onClick={() => setOpen(value => !value)}>
          {open ? <ChevronDown size={13} aria-hidden="true" /> : <ChevronRight size={13} aria-hidden="true" />}
          {open ? t('workflow.hide') : t('workflow.show')}
        </button>
      )}>
      <div id={regionId} hidden={!open}>
        {open && (query.isLoading ? (
          <div className="p-3"><LoadingRows rows={2} label={t('workflow.loading')} /></div>
        ) : query.isError ? (
          <div className="p-3"><LoadError onRetry={() => query.refetch()}>{t('workflow.loadError', { message: errorDetail(query.error) })}</LoadError></div>
        ) : query.data ? <WorkflowBody data={query.data} /> : null)}
      </div>
    </Panel>
  )
}

function WorkflowBody({ data }: { data: Projection }) {
  const { t } = useTranslation()
  const { limits, used } = data
  return (
    <>
      <div className="space-y-1.5 border-b border-surface-700 px-3 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <code className="chip font-mono">{data.definition.name}</code>
          <span className="text-fg-muted">{t('workflow.version', { version: data.definition.version })}</span>
          <Badge tone="neutral">{data.source === 'stored' ? t('workflow.stored') : t('workflow.builtin')}</Badge>
          <code className="font-mono text-fg-muted" title={data.definition_sha256}>
            {t('workflow.sha', { sha: data.definition_sha256.slice(0, 12) })}
          </code>
        </div>
        <p className="text-fg-muted">
          {data.resolved_from === 'pinned'
            ? t('workflow.resolvedPinned')
            : data.resolved_from === 'bound'
              ? t('workflow.resolvedBound', { column: data.binding.column ?? t('workflows.bindings.ownColumn') })
              : data.resolved_from === 'active'
              ? t('workflow.resolvedActive')
              : data.resolved_from === 'builtin_kind'
                ? t('workflow.resolvedKind', { kind: data.binding.kind })
                : t('workflow.resolvedDefault')}
        </p>
        {data.pinned && !data.pinned.check.runs && (
          <p role="alert" className="alert-error">
            {t('workflow.pinBroken', { reason: data.pinned.check.reason ?? '' })}
          </p>
        )}
        {!data.validation.valid && (
          <ul role="alert" className="alert-error list-none flex-col gap-1">
            {data.validation.refusals.map(r => <li key={`${r.reason}-${r.step}`}><code>{r.reason}</code> {codedText(r, r.detail)}</li>)}
          </ul>
        )}
        {!data.has_review && (
          <p className="flex items-center gap-1 text-warning"><AlertTriangle size={12} aria-hidden="true" />{t('workflow.noReview')}</p>
        )}
        <dl className="flex flex-wrap gap-x-4 gap-y-1">
          <div className="flex gap-1">
            <dt className="text-fg-muted">{t('workflow.attempt')}</dt>
            <dd className="tabular-nums text-fg">{data.attempt.number > 0 ? data.attempt.number : t('workflow.notStarted')}</dd>
          </div>
          <div className="flex gap-1">
            <dt className="text-fg-muted">{t('workflow.rework')}</dt>
            <dd className="tabular-nums text-fg">
              {used.reworks_by_source
                ? Object.entries(used.reworks_by_source).map(([source, spent]) => t('workflow.sourceUsed', { source, used: spent, limit: limits.rework })).join(' · ')
                : t('workflow.usedOf', { used: used.reworks, limit: limits.rework })}{' '}
              <span className="text-fg-muted">
                {t(limits.rework_counting === 'per_source' ? 'workflow.perSource' : `workflow.reworkSource.${limits.rework_source}`)}
              </span>
            </dd>
          </div>
          <div className="flex gap-1">
            <dt className="text-fg-muted">{t('workflow.reviewFailures')}</dt>
            <dd className="tabular-nums text-fg">{t('workflow.usedOf', { used: used.review_failures, limit: limits.review_failures })}</dd>
          </div>
        </dl>
      </div>
      <ol className="data-list" aria-label={t('workflow.stepsLabel')}>
        {data.steps.map(step => <StepRow key={step.key} step={step} beside={sideBySide(data.steps, step)} />)}
        <GuardRow guard={data.guard} />
      </ol>
      {data.after_done && (
        <section className="border-t border-surface-700 px-3 py-2.5" aria-label={t('workflow.release.afterDone')}>
          <h4 className="mb-1.5 text-xs font-medium text-fg">{t('workflow.release.afterDone')}</h4>
          <ReleaseRuns applies={data.after_done.applies} runs={data.after_done.runs} none={t('workflow.release.afterDoneNone')} />
        </section>
      )}
    </>
  )
}

function Produced({ items }: { items: ProducedItem[] }) {
  const { t } = useTranslation()
  return (
    <ul className="flex flex-wrap items-center gap-1" aria-label={t('workflow.produces')}>
      {items.map(({ item, nature }) => (
        <li key={item} className={`chip font-mono ${nature === 'claim' ? 'border-dashed' : ''}`}
          title={t(`workflow.nature.${nature}`)}>
          {nature === 'claim' && <MessageSquare size={10} aria-hidden="true" className="mr-1 inline" />}
          {nature === 'observation' && <ShieldCheck size={10} aria-hidden="true" className="mr-1 inline" />}
          {item}
          <span className="sr-only"> ({t(`workflow.nature.${nature}`)})</span>
        </li>
      ))}
    </ul>
  )
}

/**
 * The other reviews that run side by side with *step* (docs/WORKFLOWS.md
 * §3.3, slice 7): reviews of one ready set, joined by the platform from each
 * one's recorded verdict.
 */
function sideBySide(steps: WorkflowStep[], step: WorkflowStep): string[] {
  if (step.type !== 'review') return []
  return steps.filter(s => s.type === 'review' && s.ready_set === step.ready_set && s.key !== step.key).map(s => s.key)
}

function StepRow({ step, beside }: { step: WorkflowStep, beside: string[] }) {
  const { t } = useTranslation()
  const look = STEP_LOOK[step.state] ?? STEP_LOOK.not_projected
  const who = step.type === 'review' ? step.reviewer : null
  return (
    <li className="data-row space-y-1.5 px-3 py-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-fg">{t(`workflow.type.${step.type}`, { defaultValue: step.type })}</span>
        <code className="chip font-mono">{step.key}</code>
        {step.locked && <span className="flex items-center gap-0.5 text-fg-muted"><Lock size={11} aria-hidden="true" />{t('workflow.locked')}</span>}
        {who && <span className="text-fg-muted">{t('workflow.by', { actor: who })}</span>}
        <span className="ml-auto"><StatusBadge icon={look.icon} tone={look.tone} label={t(`workflow.state.${step.state}`)} /></span>
      </div>
      {(step.verdict || step.tests?.outcome) && (
        <p className="text-fg-muted">
          {step.verdict && t('workflow.verdict', { verdict: step.verdict })}
          {step.verdict && step.tests?.outcome && ' · '}
          {step.tests?.outcome && t('workflow.tests', { outcome: step.tests.outcome })}
        </p>
      )}
      {beside.length > 0 && (
        <p className="text-fg-muted">{t('workflow.sideBySide', { steps: beside.join(', ') })}</p>
      )}
      {step.type === 'approve' && <ApproveRule config={step.config} />}
      {step.type === 'produce' && (
        <p className="text-fg-muted">{t(step.config.producer === 'console' ? 'workflow.producer.console' : 'workflow.producer.llm')}</p>
      )}
      {step.detail && <p className="line-clamp-3 whitespace-pre-wrap break-words text-fg">{step.detail}</p>}
      <div className="flex flex-wrap items-center gap-2">
        {step.run_ids.map(id => (
          <Link key={`run-${id}`} to={`/evidence/${id}`} className="text-accent hover:underline">{t('workflow.run', { id })}</Link>
        ))}
        {step.verification_ids.map(id => <span key={`v-${id}`} className="text-fg-muted">{t('workflow.verification', { id })}</span>)}
        {step.event_ids.length > 0 && (
          <span className="text-fg-muted">{t('workflow.events', { ids: step.event_ids.map(id => `#${id}`).join(', ') })}</span>
        )}
      </div>
      <Produced items={step.produces} />
    </li>
  )
}

/**
 * Who an `approve` step lets accept (docs/WORKFLOWS.md I9, slice 5): a person
 * only, or the Manager policy's accept rules it names, of which only those the
 * company's policy also names apply; and whether it asks every time.
 */
function ApproveRule({ config }: { config: Record<string, unknown> }) {
  const { t } = useTranslation()
  const approver = config.approver
  const rules = Array.isArray(approver) ? approver.map(String).join(', ') : ''
  let who: string | null = null
  if (approver === 'person_only') who = t('workflow.approver.personOnly')
  else if (rules) who = t('workflow.approver.rules', { rules })
  const when = config.when === 'always' ? t('workflow.approver.always') : t('workflow.approver.guard')
  return <p className="text-fg-muted">{who ? `${when} ${who}` : when}</p>
}

function GuardRow({ guard }: { guard: WorkflowGuard }) {
  const { t } = useTranslation()
  const look = GUARD_LOOK[guard.state] ?? GUARD_LOOK.waiting
  const holds = guard.hold_reasons ?? []
  return (
    <li className="data-row space-y-1.5 px-3 py-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-fg">{t('workflow.guard')}</span>
        <code className="chip font-mono">{GUARD_KEY}</code>
        <span className="flex items-center gap-0.5 text-fg-muted"><Lock size={11} aria-hidden="true" />{t('workflow.locked')}</span>
        <span className="ml-auto"><StatusBadge icon={look.icon} tone={look.tone} label={t(`workflow.guardState.${guard.state}`)} /></span>
      </div>
      <p className="text-fg-muted">{t('workflow.guardRule')}</p>
      {(guard.reasons ?? []).length > 0 && (
        <ul className="list-none space-y-0.5 text-fg">
          {(guard.reasons ?? []).map(reason => <li key={reason}>{t(`workflow.reason.${reason}`, { defaultValue: reason })}</li>)}
        </ul>
      )}
      {guard.closed_by?.actor && <p className="text-fg-muted">{t('workflow.closedBy', { actor: guard.closed_by.actor })}</p>}
      {holds.length > 0 && (
        <div>
          <p className="text-fg-muted">{t(guard.hold_source === 'recorded' ? 'workflow.holdRecorded' : 'workflow.holdCheck')}</p>
          <ul className="list-disc space-y-0.5 pl-4 text-fg">
            {holds.map(reason => <li key={reason} className="break-words">{reason}</li>)}
          </ul>
        </div>
      )}
      {guard.hold_source === 'unavailable' && <p className="text-warning">{t('workflow.holdUnavailable')}</p>}
    </li>
  )
}

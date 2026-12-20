import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ChevronDown, ChevronRight, Circle, CircleCheck, CirclePlay, ShieldX, Workflow } from 'lucide-react'
import { errorDetail } from '../services/api'
import { useSprintWorkflow, type ReleaseApplies, type ReleaseRun } from '../services/workflows'
import { Badge, LoadError, LoadingRows, Panel, StatusBadge, type StatusLook } from './ui'

const RUN_LOOK: Record<ReleaseRun['state'], StatusLook> = {
  running: { icon: CirclePlay, tone: 'brand' },
  done: { icon: CircleCheck, tone: 'success' },
  refused: { icon: ShieldX, tone: 'danger' },
}

/**
 * The runs of an after-done or sprint workflow (docs/WORKFLOWS.md §3.5, slice 8; issue #829): the pinned version,
 * each step's state and the outcome the platform recorded for it (an integration's status, a publication, a
 * delivery). An outcome is a record, never a verdict on the task: a failed step never moves a task out of done.
 * Every state and outcome here is the server's.
 */
export function ReleaseRuns({ applies, runs, none }: { applies: ReleaseApplies | null; runs: ReleaseRun[]; none: string }) {
  const { t } = useTranslation()
  return (
    <div className="space-y-2 text-xs">
      <p className="text-fg-muted">
        {applies
          ? t('workflow.release.applies', { name: applies.name, version: applies.version })
          : none}
      </p>
      {runs.length > 0 && (
        <ol className="data-list rounded-md border border-surface-700" aria-label={t('workflow.release.runs')}>
          {runs.map(run => <RunRow key={run.id} run={run} />)}
        </ol>
      )}
    </div>
  )
}

function RunRow({ run }: { run: ReleaseRun }) {
  const { t } = useTranslation()
  const look = RUN_LOOK[run.state] ?? RUN_LOOK.running
  return (
    <li className="data-row space-y-1 px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <code className="chip font-mono">{run.name}</code>
        <span className="text-fg-muted">{t('workflow.version', { version: run.version })}</span>
        <code className="font-mono text-fg-muted" title={run.graph_sha256}>{t('workflow.sha', { sha: run.graph_sha256.slice(0, 12) })}</code>
        {!run.intact && <Badge tone="danger">{t('workflow.release.broken')}</Badge>}
        <span className="ml-auto"><StatusBadge icon={look.icon} tone={look.tone} label={t(`workflow.release.state.${run.state}`)} /></span>
      </div>
      {run.reason && <p className="text-danger">{t('workflow.release.refused', { reason: run.reason })}</p>}
      <ul className="list-none space-y-0.5">
        {run.steps.map(step => (
          <li key={step.key} className="flex flex-wrap items-center gap-2">
            {step.state === 'done'
              ? <CircleCheck size={11} aria-hidden="true" className="text-success" />
              : <Circle size={11} aria-hidden="true" className="text-fg-muted" />}
            <span className="text-fg">{t(`workflow.type.${step.type}`, { defaultValue: step.type })}</span>
            <code className="font-mono text-fg-muted">{step.key}</code>
            <span className="text-fg-muted">
              {step.state === 'done'
                ? t('workflow.release.outcome', { outcome: step.outcome?.outcome ?? '' })
                : t('workflow.release.pending')}
            </span>
            {step.outcome?.reason && <span className="break-words text-fg-muted">{step.outcome.reason}</span>}
            {step.outcome?.url && (
              <a href={step.outcome.url} target="_blank" rel="noreferrer noopener" className="text-accent hover:underline">
                {t('workflow.release.request')}
              </a>
            )}
          </li>
        ))}
      </ul>
    </li>
  )
}

/** The sprint workflow that applies at the close (`GET /v1/sprints/{id}/workflow`), read when opened. */
export function SprintWorkflowPanel({ sprintId }: { sprintId: number }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const regionId = useId()
  const query = useSprintWorkflow(sprintId, open)
  return (
    <Panel headingLevel={3}
      title={<span className="flex items-center gap-1.5"><Workflow size={13} aria-hidden="true" className="text-fg-muted" />{t('workflow.release.sprintTitle')}</span>}
      actions={(
        <button type="button" className="btn-tool" aria-expanded={open} aria-controls={regionId} onClick={() => setOpen(value => !value)}>
          {open ? <ChevronDown size={13} aria-hidden="true" /> : <ChevronRight size={13} aria-hidden="true" />}
          {open ? t('workflow.hide') : t('workflow.show')}
        </button>
      )}>
      <div id={regionId} hidden={!open} className="p-3">
        {open && (query.isLoading ? (
          <LoadingRows rows={2} label={t('workflow.loading')} />
        ) : query.isError ? (
          <LoadError onRetry={() => query.refetch()}>{t('workflow.loadError', { message: errorDetail(query.error) })}</LoadError>
        ) : query.data ? (
          <ReleaseRuns applies={query.data.applies} runs={query.data.runs} none={t('workflow.release.sprintBuiltin')} />
        ) : null)}
      </div>
    </Panel>
  )
}

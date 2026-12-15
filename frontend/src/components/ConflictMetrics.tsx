/**
 * A company's merge-conflict metrics (issue #781, point 7), on the Sprints
 * page beside the other learning tiles. Every number is observed: read from
 * the integrations the backend recorded (git's merges, the daemon's verdict
 * on each DevOps resolution), never from an agent's message. Reverts are the
 * daemon's ancestry check of each committed resolution at the sprint's later
 * integrations; before one was observed they read "not measured", never a guess.
 */
import { useTranslation } from 'react-i18next'
import { ShieldCheck } from 'lucide-react'
import { percent, useConflictMetrics } from '../services/conflictMetrics'
import { CountPill, Panel } from './ui'

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-md border border-surface-700 px-3 py-2">
      <dt className="text-xs text-fg-muted">{label}</dt>
      <dd className="text-lg tabular-nums text-fg">{value}</dd>
      {hint && <dd className="text-meta">{hint}</dd>}
    </div>
  )
}

export function ConflictMetrics({ companyId }: { companyId: number }) {
  const { t } = useTranslation()
  const { data } = useConflictMetrics(companyId)
  if (!data) return null
  const none = t('conflictMetrics.none')
  const resolved = percent(data.resolved_without_person_share)
  const held = percent(data.agent_resolutions.held_share)
  const agent = data.agent_resolutions
  const reverts = data.reverted
  const reverted = percent(reverts.share)

  return (
    <Panel title={t('conflictMetrics.title')}
      count={<CountPill count={data.conflicts} label={t('conflictMetrics.count', { count: data.conflicts })} />}>
      <div className="space-y-3 p-3 text-base">
        <p className="flex items-center gap-1.5 text-xs text-fg-muted">
          <ShieldCheck size={13} className="shrink-0" aria-hidden="true" />
          <span>{t('conflictMetrics.observed')}</span>
        </p>
        {data.sprints_integrated === 0 ? (
          <p className="text-xs text-fg-muted">{t('conflictMetrics.noIntegrations')}</p>
        ) : (
          <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label={t('conflictMetrics.perSprint')}
              value={data.conflicts_per_sprint === null ? none : data.conflicts_per_sprint.toFixed(2)}
              hint={t('conflictMetrics.perSprintHint', { conflicts: data.conflicts, sprints: data.sprints_integrated })} />
            <Stat label={t('conflictMetrics.resolvedWithoutPerson')}
              value={resolved === null ? none : `${resolved}%`}
              hint={t('conflictMetrics.resolvedHint', { resolved: data.resolved_without_person, deterministic: data.deterministic_resolutions })} />
            <Stat label={t('conflictMetrics.held')}
              value={held === null ? none : `${held}%`}
              hint={t('conflictMetrics.heldHint', { held: agent.held, kept: agent.kept, awaiting: agent.awaiting })} />
            <Stat label={t('conflictMetrics.reverted')}
              value={reverted === null ? t('conflictMetrics.unmeasured') : `${reverted}%`}
              hint={t('conflictMetrics.revertedHint', {
                reverted: reverts.reverted, inHistory: reverts.in_history, unobserved: reverts.unobserved,
              })} />
          </dl>
        )}
      </div>
    </Panel>
  )
}

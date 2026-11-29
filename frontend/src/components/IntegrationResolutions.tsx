/**
 * DevOps's attempts at a sprint integration's merge conflicts (issue #781),
 * newest first, beside the integration they were made on. The resolver's
 * answer, and a refusal's reason, is a claim; the per-file checks and the
 * commit are what the workspace daemon observed, and only a `committed`
 * attempt was written to the sprint branch.
 */
import { useTranslation } from 'react-i18next'
import { Ban, CheckCircle2, CircleAlert, FileWarning, ShieldCheck, XCircle } from 'lucide-react'
import type { ConflictResolution, IntegrationHistoryEntry } from '../services/integration'
import { StatusBadge, type StatusLook, statusLook } from './ui'

const LOOKS: Record<string, StatusLook> = {
  committed: { icon: CheckCircle2, tone: 'success' },
  refused: { icon: Ban, tone: 'warning' },
  unusable: { icon: FileWarning, tone: 'warning' },
  failed: { icon: XCircle, tone: 'danger' },
  checks_failed: { icon: CircleAlert, tone: 'danger' },
}

function Attempt({ attempt }: { attempt: ConflictResolution }) {
  const { t } = useTranslation()
  const look = statusLook(LOOKS, attempt.status)
  const observed = attempt.observed
  return (
    <li className="space-y-1.5 px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge icon={look.icon} tone={look.tone}
          label={t(`conflictResolution.status.${attempt.status}`, { defaultValue: attempt.status })} />
        <span className="text-gray-300">{attempt.resolver}</span>
        {attempt.branch && <code className="font-mono text-gray-400">{attempt.branch}</code>}
        {attempt.task_id != null && <span className="text-gray-400">#{attempt.task_id}</span>}
      </div>
      {(attempt.files?.length ?? 0) > 0 && (
        <p className="text-gray-400">
          {t('conflictResolution.files')}: {attempt.files?.map(f => <code key={f} className="mr-1 font-mono">{f}</code>)}
        </p>
      )}
      {attempt.reason && (
        <p className="text-gray-400">
          <span className="font-medium text-gray-300">{t('conflictResolution.reason')}</span> {attempt.reason}
        </p>
      )}
      {observed ? (
        <div className="space-y-1">
          <p className="flex items-center gap-1.5 text-gray-400">
            <ShieldCheck size={12} aria-hidden="true" className="shrink-0" />
            {t('conflictResolution.observedTitle')}
            {observed.commit && (
              <> · {t('conflictResolution.commit')} <code className="font-mono text-gray-300">{observed.commit.slice(0, 7)}</code></>
            )}
          </p>
          {observed.problems.length > 0 && (
            <ul className="list-disc pl-5 text-red-300" aria-label={t('conflictResolution.problems')}>
              {observed.problems.map((p, i) => <li key={i}>{p}</li>)}
            </ul>
          )}
          {observed.file_checks.length > 0 && (
            <ul className="space-y-0.5" aria-label={t('conflictResolution.fileChecks')}>
              {observed.file_checks.map((check, i) => (
                <li key={`${check.path}-${i}`} className="flex flex-wrap items-center gap-2">
                  {check.ok
                    ? <CheckCircle2 size={12} aria-hidden="true" className="text-emerald-400" />
                    : <XCircle size={12} aria-hidden="true" className="text-red-400" />}
                  <code className="font-mono text-gray-300">{check.path}</code>
                  <span className="text-gray-400">
                    {check.ok ? t('conflictResolution.checkPassed') : t('conflictResolution.checkFailed')}
                  </span>
                  {(check.problems?.length ?? 0) > 0 && (
                    <span className="text-red-300">{check.problems?.join('; ')}</span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : (
        <p className="text-meta">{t('conflictResolution.notChecked')}</p>
      )}
    </li>
  )
}

/** The attempts recorded across the plan's integrations; nothing when there is none. */
export function IntegrationResolutions({ history }: { history: IntegrationHistoryEntry[] | undefined }) {
  const { t } = useTranslation()
  const rows = (history ?? []).filter(row => (row.resolutions?.length ?? 0) > 0)
  if (rows.length === 0) return null
  return (
    <section aria-label={t('conflictResolution.title')} className="space-y-2 text-xs">
      <h4 className="font-medium text-gray-200">{t('conflictResolution.title')}</h4>
      <p className="text-meta">{t('conflictResolution.claimNote')}</p>
      {rows.map(row => (
        <div key={row.id} className="rounded-md border border-surface-700">
          <p className="border-b border-surface-700 px-3 py-1.5 text-gray-400">
            {t('conflictResolution.onIntegration', {
              id: row.id,
              status: t(`integrationReview.status.${row.status}`, { defaultValue: row.status }),
            })}
          </p>
          <ol className="data-list">
            {[...(row.resolutions ?? [])].reverse().map((attempt, i) => <Attempt key={i} attempt={attempt} />)}
          </ol>
        </div>
      ))}
    </section>
  )
}

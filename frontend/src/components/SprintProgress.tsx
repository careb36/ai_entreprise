/**
 * SprintProgress — the Sprint page's progress card (issue #531): the claimed
 * and verified lines from `GET /v1/sprints/{id}/progress`, the tasks by their
 * latest verdict, whether the closed sprint's snapshot still matches the
 * digest sealed in the audit chain, and, for a sprint planned from a
 * specification, each requirement's coverage across its sprints. The two lines
 * over time open on demand.
 */
import { useTranslation } from 'react-i18next'
import { Activity, ShieldAlert, ShieldCheck } from 'lucide-react'
import { useSpecificationProgress, useSprintProgress } from '../hooks/useSprintProgress'
import type { CoverageState, ProgressVerdict, SprintProgress as Progress } from '../services/api'
import { SprintProgressChart } from './SprintProgressChart'
import { Disclosure } from './ui'

const VERDICTS: ProgressVerdict[] = ['verified', 'refuted', 'unverifiable', 'none']
const REFRESH_MS = 30_000

function Seal({ progress }: { progress: Progress }) {
  const { t } = useTranslation()
  if (progress.source === 'live') {
    return (
      <span className="text-meta inline-flex items-center gap-1">
        <Activity size={11} aria-hidden="true" />
        <span>{t('sprintProgress.live', { defaultValue: 'Live, from the task events' })}</span>
      </span>
    )
  }
  const snapshot = progress.snapshot
  const intact = snapshot?.verification?.intact
  return (
    <span className={`inline-flex items-center gap-1 text-xs ${intact ? 'text-fg-muted' : 'text-danger'}`} title={snapshot?.digest}>
      {intact ? <ShieldCheck size={11} aria-hidden="true" /> : <ShieldAlert size={11} aria-hidden="true" />}
      <span>{intact
        ? t('sprintProgress.sealed', { defaultValue: 'Sealed at close {{n}}; digest and audit chain verified', n: snapshot?.close_number })
        : t('sprintProgress.sealBroken', { defaultValue: 'Sealed at close {{n}}; the digest or the audit chain does not verify', n: snapshot?.close_number })}</span>
    </span>
  )
}

function Coverage({ specId }: { specId: number }) {
  const { t } = useTranslation()
  const query = useSpecificationProgress(specId)
  if (!query.data || query.data.requirements.length === 0) return null
  const label = (state: CoverageState) => t(`sprintProgress.coverage.${state}`, { defaultValue: state })
  const title = t('sprintProgress.coverageTitle', { defaultValue: 'Requirements across the specification’s sprints' })
  return (
    <div className="space-y-2 border-t border-surface-700 pt-3">
      <h4 className="text-xs font-semibold text-fg">{title}</h4>
      {/* Scrolls sideways on a phone, so the keyboard has to reach it (WCAG 2.2 SC 2.1.1). */}
      <div className="focus-ring overflow-x-auto" role="region" tabIndex={0} aria-label={title}>
      <table className="w-full text-left text-xs text-fg">
        <thead>
          <tr className="text-xs text-fg-muted">
            <th className="py-1 pr-3 font-medium">{t('sprintProgress.requirement', { defaultValue: 'Requirement' })}</th>
            <th className="py-1 pr-3 text-right font-medium">{t('sprintProgress.tasks', { defaultValue: 'Tasks' })}</th>
            <th className="py-1 pr-3 text-right font-medium">{t('sprintProgress.claimed', { defaultValue: 'Delivered (claimed)' })}</th>
            <th className="py-1 pr-3 text-right font-medium">{t('sprintProgress.done', { defaultValue: 'Done' })}</th>
            <th className="py-1 pr-3 text-right font-medium">{t('sprintProgress.verified', { defaultValue: 'Verified' })}</th>
            <th className="py-1 font-medium">{t('sprintProgress.state', { defaultValue: 'State' })}</th>
          </tr>
        </thead>
        <tbody>
          {query.data.requirements.map(row => (
            <tr key={row.requirement} className="border-t border-surface-700">
              <td className="py-1 pr-3 font-mono">{row.requirement}</td>
              <td className="py-1 pr-3 text-right tabular-nums">{row.tasks.length}</td>
              <td className="py-1 pr-3 text-right tabular-nums">{row.claimed}</td>
              <td className="py-1 pr-3 text-right tabular-nums">{row.done}</td>
              <td className="py-1 pr-3 text-right tabular-nums">{row.verified}</td>
              <td className="py-1"><span className="chip">{label(row.state)}</span></td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </div>
  )
}

export function SprintProgress({ sprintId, live = false, specificationId }: {
  sprintId: number
  live?: boolean
  specificationId?: number | null
}) {
  const { t } = useTranslation()
  const query = useSprintProgress(sprintId, live ? REFRESH_MS : false)
  const progress = query.data
  const { claimed, gap } = progress?.series.final ?? { claimed: 0, gap: 0 }
  return (
    <section className="panel" aria-labelledby="sprint-progress-title">
      <header className="panel-header">
        <h3 id="sprint-progress-title" className="panel-title">
          {t('sprintProgress.title', { defaultValue: 'Claimed done versus verified' })}
        </h3>
        {progress && <span className="ml-auto"><Seal progress={progress} /></span>}
      </header>
      <div className="space-y-3 p-3">
      {query.isError ? (
        <p role="alert" className="text-xs text-danger">{t('sprintProgress.loadError', { defaultValue: 'Could not load the sprint’s progress.' })}</p>
      ) : !progress ? (
        <p role="status" className="text-xs text-fg-muted">{t('common.loading', { defaultValue: 'Loading...' })}</p>
      ) : (
        <>
          <p className="text-sm text-fg">
            {claimed === 0 ? t('sprintProgress.noneClaimed')
              : gap === 0 ? t('sprintProgress.allVerified', { count: claimed })
              : t('sprintProgress.gapSummary', { defaultValue: '{{gap}} of {{claimed}} tasks claimed delivered are not verified.', gap, claimed })}
          </p>
          {/* The latest verdicts, only when they add to the sentence above. */}
          {gap > 0 && (
            <dl className="flex flex-wrap gap-4 text-xs text-fg-muted">
              {VERDICTS.filter(verdict => (progress.series.final.verification[verdict] ?? 0) > 0).map(verdict => (
                <div key={verdict} className="flex gap-1">
                  <dt>{t(`sprintProgress.verdict.${verdict}`, { defaultValue: verdict })}</dt>
                  <dd className="tabular-nums text-fg">{progress.series.final.verification[verdict]}</dd>
                </div>
              ))}
            </dl>
          )}
          <Disclosure variant="inline" summary={t('sprintProgress.overTime')}>
            <SprintProgressChart series={progress.series} />
          </Disclosure>
        </>
      )}
      {typeof specificationId === 'number' && <Coverage specId={specificationId} />}
      </div>
    </section>
  )
}

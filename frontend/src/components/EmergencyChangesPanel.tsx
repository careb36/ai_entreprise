import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { Clock, ShieldCheck, ShieldX, Siren, type LucideIcon } from 'lucide-react'
import { useApproveEmergency, useSodReport } from '../hooks/useDuties'
import { errorDetail, type EmergencyChange, type EmergencyState } from '../services/api'
import { Panel, StatusBadge, type StatusTone } from './ui'

/** Each state as an icon, a word and a tone: never the colour alone. */
const STATE_LOOK: Record<EmergencyState, { icon: LucideIcon; tone: StatusTone }> = {
  pending: { icon: Clock, tone: 'warning' },
  approved: { icon: ShieldCheck, tone: 'success' },
  overdue: { icon: ShieldX, tone: 'danger' },
}

function when(value: string | null, locale: string): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(locale, { dateStyle: 'medium', timeStyle: 'short' })
}

/** What the change was: the record's name when the backend gave one, else its kind and number. */
export function subjectOf(t: TFunction, row: EmergencyChange): string {
  return row.subject.label ?? t(`duties.emergencies.subject.${row.subject.kind}`, { id: row.subject.id })
}

/** The state the backend computed; an approval after the deadline says so beside it. */
export function EmergencyStateBadge({ row }: { row: EmergencyChange }) {
  const { t } = useTranslation()
  const look = row.state === 'approved' && row.violation ? STATE_LOOK.overdue : STATE_LOOK[row.state]
  const label = row.state === 'approved' && row.violation
    ? `${t('duties.emergencies.state.approved')} · ${t('duties.emergencies.late')}`
    : t(`duties.emergencies.state.${row.state}`)
  return <StatusBadge icon={look.icon} tone={look.tone} label={label} />
}

/**
 * One emergency change: what went through, who declared it and why (their
 * words, shown as text), its deadline and state, and, while it waits, the
 * after-the-fact approval another person gives (the backend refuses the
 * declarer and whoever asked for the work).
 */
export function EmergencyItem({ companyId, row, canApprove }: { companyId: number | null; row: EmergencyChange; canApprove: boolean }) {
  const { t, i18n } = useTranslation()
  return (
    <li className="space-y-1.5 rounded-md border border-surface-700 p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <EmergencyStateBadge row={row} />
        <span className="font-medium text-fg">{t(`duties.actions.${row.action}`, { defaultValue: row.action })}</span>
        <span className="text-fg">{subjectOf(t, row)}</span>
      </div>
      <p className="text-xs text-fg-muted">
        {t('duties.emergencies.declared', { by: row.declared_by.label ?? '—', when: when(row.declared_at, i18n.language) })}
        {' · '}
        {t('duties.emergencies.deadline', { when: when(row.deadline, i18n.language) })}
      </p>
      <div className="text-xs">
        <span className="text-fg-muted">{t('duties.emergencies.reason')} </span>
        <span className="whitespace-pre-wrap break-words text-fg">{row.reason}</span>
      </div>
      {row.approved_by && (
        <p className="text-xs text-fg-muted">
          {t('duties.emergencies.approved', { by: row.approved_by.label ?? '—', when: when(row.approved_at, i18n.language) })}
          {row.approval_note ? ` · ${row.approval_note}` : ''}
        </p>
      )}
      {canApprove && row.state !== 'approved' && <ApproveForm companyId={companyId} row={row} />}
    </li>
  )
}

function ApproveForm({ companyId, row }: { companyId: number | null; row: EmergencyChange }) {
  const { t } = useTranslation()
  const approve = useApproveEmergency(companyId)
  const [note, setNote] = useState('')
  return (
    <form
      className="flex flex-wrap items-end gap-2 border-t border-surface-700 pt-2"
      aria-label={t('duties.emergencies.approveFor', { subject: subjectOf(t, row) })}
      onSubmit={e => {
        e.preventDefault()
        approve.mutate({ changeId: row.id, note: note.trim() || null })
      }}
    >
      <label className="block min-w-[12rem] flex-1">
        <span className="input-label">{t('duties.emergencies.note')}</span>
        <input className="input w-full" maxLength={500} value={note} onChange={e => setNote(e.target.value)} />
      </label>
      <button type="submit" className="btn-primary btn-sm" disabled={approve.isPending}>{t('duties.emergencies.approve')}</button>
      <p className="w-full text-xs text-fg-muted">{t('duties.emergencies.approveHint')}</p>
      {approve.isError && <p role="alert" className="alert-error w-full text-base">{errorDetail(approve.error)}</p>}
    </form>
  )
}

/**
 * Emergency changes (issue #831; COBIT 2019 BAI06.02, ITIL 4 emergency
 * change): every release or held delivery let through while the rule refused
 * it, with the cap's use in the window, each one's state as the backend
 * computed it, and the after-the-fact approval for those still waiting.
 */
export default function EmergencyChangesPanel({ companyId, canApprove }: { companyId: number | null; canApprove: boolean }) {
  const { t } = useTranslation()
  const report = useSodReport(companyId, true)
  // The report panel shows a failed load; this one waits for the data.
  if (!report.data) return null
  const rows = report.data.emergencies ?? []
  const counts = report.data.emergency_counts
  return (
    <Panel title={t('duties.emergencies.title')} count={rows.length}>
      <div className="space-y-3 p-3">
        <p className="flex items-start gap-1.5 text-xs text-fg-muted">
          <Siren size={12} aria-hidden="true" className="mt-0.5 flex-shrink-0" />{t('duties.emergencies.intro')}
        </p>
        {counts && (
          <p role="status" className="text-sm text-fg">
            {t('duties.emergencies.counts', {
              used: counts.used, cap: counts.cap, days: counts.window_days, pending: counts.pending, overdue: counts.overdue, hours: counts.deadline_hours,
            })}
          </p>
        )}
        {rows.length === 0
          ? <p className="text-xs text-fg-muted">{t('duties.emergencies.none')}</p>
          : (
            <ul className="space-y-2" aria-label={t('duties.emergencies.title')}>
              {rows.map(row => <EmergencyItem key={row.id} companyId={companyId} row={row} canApprove={canApprove} />)}
            </ul>
          )}
      </div>
    </Panel>
  )
}

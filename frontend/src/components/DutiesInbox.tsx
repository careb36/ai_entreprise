import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { CalendarClock, Siren } from 'lucide-react'
import type { AccessReviewReminder, EmergencyChange } from '../services/api'
import { EmergencyItem } from './EmergencyChangesPanel'
import { Badge } from './ui'

function formatDay(value: string | null, locale: string, fallback: string): string {
  if (!value) return fallback
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString(locale)
}

/**
 * The access review while it is due or missed (issue #831): the backend sends
 * it to a signed-in Owner only, the one who completes it under Duties and
 * access. A missed one is an alert; a due one a note.
 */
export function AccessReviewReminderNotice({ reminder }: { reminder?: AccessReviewReminder | null }) {
  const { t, i18n } = useTranslation()
  if (!reminder) return null
  const text = t(`duties.reminder.${reminder.state}`, { due: formatDay(reminder.due_at, i18n.language, t('duties.review.now')) })
  return (
    <section aria-labelledby="inbox-access-review" className="space-y-2">
      <h2 id="inbox-access-review" className="flex items-center gap-2 text-md font-semibold text-fg">
        <CalendarClock size={15} aria-hidden="true" />{t('duties.reminder.title')}
      </h2>
      <div role={reminder.state === 'missed' ? 'alert' : 'status'}
        className={reminder.state === 'missed' ? 'alert-error text-base' : 'text-base text-fg'}>
        {text}{' '}
        <Link to="/company/duties" className="text-accent hover:underline">{t('duties.reminder.open')}</Link>
      </div>
    </section>
  )
}

/**
 * Emergency changes waiting for another person's approval after the fact
 * (issue #831): a decision only a person takes, so they are in the inbox
 * and its total. A Manager approves here; the backend refuses the declarer
 * and whoever asked for the work.
 */
export function InboxEmergencies({ companyId, rows, canApprove }: { companyId: number; rows?: EmergencyChange[]; canApprove: boolean }) {
  const { t } = useTranslation()
  if (!rows || rows.length === 0) return null
  return (
    <section aria-labelledby="inbox-emergencies" className="space-y-3">
      <h2 id="inbox-emergencies" className="flex items-center gap-2 text-md font-semibold text-fg">
        <Siren size={15} aria-hidden="true" className="text-warning" />
        {t('duties.emergencies.inboxTitle')}
        <Badge tone="accent">{rows.length}</Badge>
      </h2>
      <p className="text-xs text-fg-subtle">{t('duties.emergencies.inboxHint')}</p>
      <ul className="space-y-2">
        {rows.map(row => <EmergencyItem key={row.id} companyId={companyId} row={row} canApprove={canApprove} />)}
      </ul>
    </section>
  )
}

/**
 * "Finish your review", as a pull request has it: a Manager comments,
 * approves or requests changes, carrying the comments left on the lines;
 * everyone sees the reviews submitted so far and what each one did.
 */
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Loader2, MessageSquare } from 'lucide-react'
import { errorDetail } from '../services/api'
import { isWaiting } from '../lib/reviewComments'
import { type ReviewEvent, useReviewComments, useRunReviews, useSubmitReview } from '../services/runReviews'
import { EmergencyReason, emergencyIncomplete, emergencyReasonOf, useEmergencyDraft } from './EmergencyReason'

/** The decisions a review can carry, in the order a pull request offers them. */
export const REVIEW_EVENTS: readonly ReviewEvent[] = ['comment', 'approve', 'request_changes']

const EVENT_BADGES: Record<ReviewEvent, string> = {
  comment: 'bg-surface-raised text-fg',
  approve: 'bg-success-subtle text-success',
  request_changes: 'bg-danger-subtle text-danger',
}

export function ReviewPanel({ companyId, runId, canReview }: { companyId: number; runId: number; canReview: boolean }) {
  const { t } = useTranslation()
  const reviews = useRunReviews(companyId, runId)
  const comments = useReviewComments(companyId, runId)
  const submit = useSubmitReview(companyId, runId)
  const [event, setEvent] = useState<ReviewEvent>('comment')
  const [body, setBody] = useState('')
  // Only an approval may go through as an emergency change (issue #831).
  const [emergency, setEmergency] = useEmergencyDraft()
  const pendingComments = (comments.data?.comments ?? []).filter(isWaiting).length
  const submitted = reviews.data?.reviews ?? []

  const send = (e: React.FormEvent) => {
    e.preventDefault()
    const emergencyReason = event === 'approve' ? emergencyReasonOf(emergency) : null
    submit.mutate({ event, body: body.trim(), ...(emergencyReason ? { emergencyReason } : {}) }, {
      onSuccess: () => { setBody(''); setEvent('comment'); setEmergency({ on: false, reason: '' }) },
    })
  }

  return (
    <section aria-labelledby="review-panel-title" className="card space-y-3 p-4">
      <h2 id="review-panel-title" className="flex items-center gap-2 text-base font-semibold text-fg">
        <MessageSquare size={14} aria-hidden="true" />
        {t('review.panel.title')}
      </h2>
      {submitted.length > 0 && (
        <ol className="space-y-2" aria-label={t('review.panel.history')}>
          {submitted.map(review => (
            <li key={review.id} className="rounded-lg border border-surface-700 p-2 text-base">
              <div className="flex flex-wrap items-center gap-2">
                <span className={`badge ${EVENT_BADGES[review.event]}`}>{t(`review.event.${review.event}`)}</span>
                <span className="text-fg">{review.author_name}</span>
                <span className="text-xs text-fg-subtle">{t(`review.outcome.${review.outcome}`)}</span>
              </div>
              {review.body && <p className="mt-1 whitespace-pre-wrap text-fg">{review.body}</p>}
            </li>
          ))}
        </ol>
      )}
      {canReview ? (
        <form onSubmit={send} className="space-y-2">
          <label className="block text-xs text-fg-muted">
            {t('review.panel.bodyLabel')}
            <textarea value={body} onChange={e => setBody(e.target.value)} rows={3} maxLength={8000}
              className="mt-1 w-full rounded border border-border-strong bg-surface-900 p-2 text-base text-fg" />
          </label>
          <fieldset className="flex flex-wrap gap-4 text-base text-fg">
            <legend className="sr-only">{t('review.panel.decision')}</legend>
            {REVIEW_EVENTS.map(name => (
              <label key={name} className="flex items-center gap-1.5">
                <input type="radio" name="review-event" value={name} checked={event === name} onChange={() => setEvent(name)} />
                {t(`review.event.${name}`)}
              </label>
            ))}
          </fieldset>
          <p className="text-xs text-fg-subtle">{t(`review.panel.hint.${event}`)}</p>
          {event === 'approve' && <EmergencyReason draft={emergency} onChange={setEmergency} />}
          <div className="flex flex-wrap items-center gap-3">
            <button type="submit" disabled={submit.isPending || (event === 'approve' && emergencyIncomplete(emergency))}
              className="btn btn-primary btn-sm flex items-center gap-1.5">
              {submit.isPending && <Loader2 size={13} className="animate-spin" />}
              {t('review.panel.submit')}
            </button>
            {pendingComments > 0 && (
              <span className="text-xs text-fg-muted">{t('review.panel.pendingComments', { count: pendingComments })}</span>
            )}
          </div>
          {submit.isError && <p role="alert" className="text-base text-danger">{errorDetail(submit.error)}</p>}
          {submit.isSuccess && <p role="status" className="text-base text-success">{t(`review.outcome.${submit.data.outcome}`)}</p>}
        </form>
      ) : (
        submitted.length === 0 && <p className="text-base text-fg-subtle">{t('review.panel.none')}</p>
      )}
    </section>
  )
}

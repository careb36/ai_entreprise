import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { MessageSquareQuote } from 'lucide-react'
import type { AgentRun } from '../../services/api'
import { useApproveAgentRun } from '../../hooks/useQueries'
import { isInHouseRun } from '../../lib/taskEvidence'
import { useAuthStore } from '../../store/useAuthStore'
import { Button, Disclosure, Field, Input, Panel, Select, Textarea } from '../../components/ui'

const REJECTION_CATEGORIES = ['scope', 'quality', 'security', 'other'] as const
type Decision = '' | 'approved' | 'rejected'

/** The Reviewer agent's suggestion: a claim, dashed under a speech mark, never filled into the form. */
function Suggestion({ run }: { run: AgentRun }) {
  const { t } = useTranslation()
  return (
    <aside className="rounded-md border border-dashed border-border-strong/60 p-3 text-sm" aria-label={t('evidence.suggestionTitle')}>
      <p className="flex items-center gap-1.5 text-xs font-semibold text-fg-muted">
        <MessageSquareQuote size={12} aria-hidden="true" />{t('evidence.suggestionTitle')} · {run.reviewed_by}
      </p>
      {run.suggested_decision ? (
        <>
          <p className="mt-1 font-semibold text-fg">
            {t(`evidence.approval.${run.suggested_decision}`)}
            {run.suggested_category ? ` · ${t(`evidence.categoryValues.${run.suggested_category}`)}` : ''}
          </p>
          {run.suggested_reason && <p className="mt-1 max-w-prose whitespace-pre-wrap leading-relaxed text-fg-muted">{run.suggested_reason}</p>}
        </>
      ) : (
        <p className="mt-1 text-fg-muted">{t('evidence.suggestionUnusable')}</p>
      )}
      <p className="text-meta mt-2">{t('evidence.suggestionNote')}</p>
    </aside>
  )
}

/**
 * The review form's draft, owned by the run's page rather than the form, so
 * switching to the Files tab and back (which unmounts the form) keeps the
 * decision, feedback, category and name a person was writing. The page keys
 * its run view by run id, so a draft never follows a person to another run.
 */
export function useReviewDraft() {
  const sessionName = useAuthStore(state => state.user?.full_name?.trim() || state.user?.email || '')
  const [approverName, setApproverName] = useState(sessionName)
  const [decision, setDecision] = useState<Decision>('')
  const [feedback, setFeedback] = useState('')
  const [category, setCategory] = useState('')
  const [formError, setFormError] = useState('')
  return {
    sessionName, approverName, setApproverName, decision, setDecision, feedback, setFeedback, category, setCategory, formError, setFormError,
  }
}

export type ReviewDraft = ReturnType<typeof useReviewDraft>

/**
 * A person's decision on the run. No decision is preselected: in a product
 * that verifies work, a person chooses the verdict they record; a preselected
 * "Approved" would be one click from a rubber stamp. The approver's name
 * starts as the signed-in person's (issue #793, phase 6) and stays editable:
 * the backend records it as typed, a claim (services/management/sod_report.py).
 * On the company's own runs the review loop decides, so the form is closed
 * until wanted there (open when the Reviewer agent looked or a draft is held).
 */
export function HumanReview({ companyId, run, draft }: { companyId: number; run: AgentRun; draft: ReviewDraft }) {
  const { t } = useTranslation()
  const approveMutation = useApproveAgentRun(companyId, run.id)
  const {
    sessionName, approverName, setApproverName, decision, setDecision, feedback, setFeedback, category, setCategory, formError, setFormError,
  } = draft

  function submitApproval(event: React.FormEvent) {
    event.preventDefault()
    if (decision === '') {
      setFormError(t('evidence.decisionRequired'))
      return
    }
    if (decision === 'rejected' && !feedback.trim()) {
      setFormError(t('evidence.feedbackRequired'))
      return
    }
    if (!approverName.trim()) {
      setFormError(t('evidence.approverRequired'))
      return
    }
    setFormError('')
    approveMutation.mutate({
      company_id: companyId,
      approver_name: approverName.trim(),
      decision,
      ...(feedback.trim() ? { feedback: feedback.trim() } : {}),
      ...(decision === 'rejected' && category ? { rejection_category: category as typeof REJECTION_CATEGORIES[number] } : {}),
    })
  }

  const form = (
      <div className="space-y-4">
        {run.reviewed_by && <Suggestion run={run} />}
        <form onSubmit={submitApproval} className="grid gap-3 md:grid-cols-2" noValidate>
          <Field label={t('evidence.decision')}>
            <Select value={decision} onChange={event => {
              const next = event.target.value as Decision
              setDecision(next)
              if (next === 'approved') setCategory('')
              setFormError('')
            }}>
              <option value="" disabled>{t('evidence.chooseDecision')}</option>
              <option value="approved">{t('evidence.approval.approved')}</option>
              <option value="rejected">{t('evidence.approval.rejected')}</option>
            </Select>
          </Field>
          <Field label={t('evidence.approverName')} hint={sessionName ? t('evidence.approverFromSession') : undefined}>
            <Input value={approverName} onChange={event => setApproverName(event.target.value)} autoComplete="name" />
          </Field>
          <Field label={decision === 'rejected' ? t('evidence.feedbackRequiredLabel') : t('evidence.feedback')} className="md:col-span-2">
            <Textarea rows={3} value={feedback} onChange={event => { setFeedback(event.target.value); setFormError('') }} />
          </Field>
          {decision === 'rejected' && (
            <Field label={t('evidence.rejectionCategory')} className="md:col-span-2">
              <Select value={category} onChange={event => setCategory(event.target.value)}>
                <option value="">{t('evidence.noCategory')}</option>
                {REJECTION_CATEGORIES.map(value => (
                  <option key={value} value={value}>{t(`evidence.categoryValues.${value}`)}</option>
                ))}
              </Select>
            </Field>
          )}
          {formError && <p role="alert" className="text-sm text-danger md:col-span-2">{formError}</p>}
          {approveMutation.isError && <p role="alert" className="text-sm text-danger md:col-span-2">{t('evidence.approvalError')}</p>}
          {approveMutation.isSuccess && <p role="status" className="text-sm text-success md:col-span-2">{t('evidence.approvalSaved')}</p>}
          <div className="md:col-span-2">
            <Button type="submit" variant="primary" loading={approveMutation.isPending}>{t('evidence.submitReview')}</Button>
          </div>
        </form>
      </div>
  )
  if (isInHouseRun(run)) {
    return (
      <Disclosure summary={t('evidence.humanReview')} description={t('evidence.humanReviewInHouse')}
        defaultOpen={Boolean(run.reviewed_by || decision || feedback)}>
        {form}
      </Disclosure>
    )
  }
  return <Panel title={t('evidence.humanReview')}><div className="p-3">{form}</div></Panel>
}

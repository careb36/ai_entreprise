import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CheckCheck, PencilLine } from 'lucide-react'
import { errorDetail } from '../services/api'
import { type ResolutionAcceptance, type ResolutionClaim, useAcceptResolution } from '../services/integration'
import { Spinner } from './ui'
import { EmergencyReason, emergencyIncomplete, emergencyReasonOf, useEmergencyDraft } from './EmergencyReason'
import { ResolutionEdit } from './ResolutionEdit'

/**
 * Accept the lines a held DevOps resolution drops (issue #781): one click for
 * a Manager. The backend decides: the person who started the sprint does not
 * accept it (segregation of duties), unless as an emergency change; the
 * daemon checks the proposal again and commits it only when it drops exactly
 * the lines shown; then the sprint is integrated again. The person may edit
 * the proposal first (`ResolutionEdit`): the edit is their claim, checked
 * the same way. This only asks.
 */
export function ResolutionAccept({ sprintId, integrationId, index, claim, accepted }: {
  sprintId: number; integrationId: number; index: number; claim?: ResolutionClaim; accepted?: ResolutionAcceptance
}) {
  const { t } = useTranslation()
  const accept = useAcceptResolution(sprintId)
  const [emergency, setEmergency] = useEmergencyDraft()
  const [editing, setEditing] = useState(false)
  const hintId = useId()
  const result = accept.data
  const blocked = accept.isPending || emergencyIncomplete(emergency)
  return (
    <div className="space-y-1.5 rounded-md border border-warning/40 bg-warning-subtle p-2">
      {!editing && (
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="btn-tool border border-warning/40 text-warning" aria-describedby={hintId}
            disabled={blocked}
            onClick={() => accept.mutate({ integrationId, index, emergencyReason: emergencyReasonOf(emergency) })}>
            {accept.isPending ? <Spinner size={13} /> : <CheckCheck size={13} aria-hidden="true" />}
            {t('conflictResolution.accept')}
          </button>
          {claim && (
            <button type="button" className="btn-tool" disabled={accept.isPending} onClick={() => setEditing(true)}>
              <PencilLine size={13} aria-hidden="true" />
              {t('conflictResolution.edit.open')}
            </button>
          )}
        </div>
      )}
      {editing && claim && (
        <ResolutionEdit claim={claim} accepted={accepted} pending={accept.isPending}
          disabled={emergencyIncomplete(emergency)} onCancel={() => setEditing(false)}
          onSubmit={edit => accept.mutate({ integrationId, index, emergencyReason: emergencyReasonOf(emergency), edit })} />
      )}
      <p id={hintId} className="text-xs text-fg-muted">{t('conflictResolution.acceptHint')}</p>
      <EmergencyReason draft={emergency} onChange={setEmergency} />
      {result && (
        <p role="status" className="text-xs text-fg">
          {result.accepted.status === 'committed'
            ? result.integration
              ? t('conflictResolution.acceptedIntegrated', { id: result.integration.id, status: t(`integrationReview.status.${result.integration.status}`, { defaultValue: result.integration.status }) })
              : t('conflictResolution.acceptedNotIntegrated', { reason: result.integration_error ?? '' })
            : t('conflictResolution.acceptNotCommitted')}
        </p>
      )}
      {accept.isError && <p role="alert" className="alert-error text-base">{errorDetail(accept.error)}</p>}
    </div>
  )
}

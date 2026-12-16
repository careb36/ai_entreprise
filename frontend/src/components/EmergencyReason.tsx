import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Siren } from 'lucide-react'

/** As the backend bounds an emergency change's reason (issue #831). */
export const EMERGENCY_REASON_MIN = 10
export const EMERGENCY_REASON_MAX = 500

export interface EmergencyDraft {
  on: boolean
  reason: string
}

export function useEmergencyDraft() {
  return useState<EmergencyDraft>({ on: false, reason: '' })
}

/** The reason to send, or null: off, or too short to send (the form says so). */
export function emergencyReasonOf(draft: EmergencyDraft): string | null {
  const reason = draft.reason.trim()
  return draft.on && reason.length >= EMERGENCY_REASON_MIN ? reason : null
}

/** Asked for, but not yet a reason the backend would take: the submit waits. */
export function emergencyIncomplete(draft: EmergencyDraft): boolean {
  return draft.on && emergencyReasonOf(draft) === null
}

/**
 * Let a release or a held delivery through as an emergency change when
 * segregation of duties would refuse the person (issue #831; COBIT 2019
 * BAI06.02). The backend decides: it is used only where the rule refuses,
 * within the company's cap, and another person approves it after the fact.
 * This only collects the person's reason, never decides.
 */
export function EmergencyReason({ draft, onChange }: { draft: EmergencyDraft; onChange: (next: EmergencyDraft) => void }) {
  const { t } = useTranslation()
  const id = useId()
  const short = draft.on && draft.reason.trim().length < EMERGENCY_REASON_MIN
  return (
    <div className="space-y-1.5">
      <label className="flex items-center gap-1.5 text-sm text-fg">
        <input type="checkbox" className="accent-accent-emphasis" checked={draft.on}
          onChange={e => onChange({ ...draft, on: e.target.checked })} />
        <Siren size={13} aria-hidden="true" className="text-warning" />
        {t('emergency.toggle')}
      </label>
      {draft.on && (
        <div className="space-y-1 rounded-md border border-warning/40 bg-warning-subtle p-2">
          <label className="block text-xs text-fg" htmlFor={`${id}-reason`}>{t('emergency.reasonLabel')}</label>
          <textarea id={`${id}-reason`} className="input w-full" rows={2} maxLength={EMERGENCY_REASON_MAX}
            aria-describedby={`${id}-hint`} value={draft.reason}
            onChange={e => onChange({ ...draft, reason: e.target.value })} />
          <p id={`${id}-hint`} className="text-xs text-fg-muted">{t('emergency.hint')}</p>
          {short && <p className="text-xs text-warning">{t('emergency.tooShort', { min: EMERGENCY_REASON_MIN })}</p>}
        </div>
      )}
    </div>
  )
}

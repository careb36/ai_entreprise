import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSodPolicy, useSodPolicyChange } from '../hooks/useDuties'
import { ShieldAlert } from 'lucide-react'
import { errorDetail, type SodMode, type SodPolicy } from '../services/api'
import { Panel } from './ui'

const MODES: SodMode[] = ['off', 'high_risk', 'all']

/**
 * Who asked for a change does not approve it (issue #543): the company's
 * mode, the access review's schedule, and the single-person exception, which
 * is explicit and audited and only offered while one person can approve.
 */
export default function SodPolicyPanel({ companyId }: { companyId: number | null }) {
  const { t } = useTranslation()
  const policy = useSodPolicy(companyId, true)
  const change = useSodPolicyChange(companyId)

  if (policy.isError) return <div role="alert" className="alert-error text-base">{errorDetail(policy.error)}</div>
  if (!policy.data) return null
  return (
    <Panel title={t('duties.policy.title')}>
      <div className="space-y-4 p-3">
        {change.isError && <div role="alert" className="alert-error text-base">{errorDetail(change.error)}</div>}
        <PolicyForm key={policy.data.updated_at ?? 'new'} policy={policy.data} change={change} />
        <div className="border-t border-surface-700 pt-3">
          <SoloException policy={policy.data} change={change} />
        </div>
      </div>
    </Panel>
  )
}

type Change = ReturnType<typeof useSodPolicyChange>

function PolicyForm({ policy, change }: { policy: SodPolicy; change: Change }) {
  const { t } = useTranslation()
  const [mode, setMode] = useState<SodMode>(policy.mode)
  const [reviewInterval, setReviewInterval] = useState(policy.review_interval_days)
  const [inactive, setInactive] = useState(policy.inactive_days)
  // The backend's defaults (issue #831) when an older backend leaves them out.
  const [emergencyCap, setEmergencyCap] = useState(policy.emergency_cap ?? 3)
  const [emergencyHours, setEmergencyHours] = useState(policy.emergency_deadline_hours ?? 72)

  return (
    <form
      className="space-y-3"
      onSubmit={e => {
        e.preventDefault()
        change.mutate({
          kind: 'update',
          data: {
            mode, review_interval_days: reviewInterval, inactive_days: inactive,
            emergency_cap: emergencyCap, emergency_deadline_hours: emergencyHours,
          },
        })
      }}
    >
      <label className="block">
        <span className="input-label">{t('duties.policy.mode')}</span>
        <select className="select w-full" value={mode} onChange={e => setMode(e.target.value as SodMode)}>
          {MODES.map(m => <option key={m} value={m}>{t(`duties.policy.modes.${m}`)}</option>)}
        </select>
      </label>
      <p className="text-xs text-fg-muted">{t(`duties.policy.modeHint.${mode}`)}</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block">
          <span className="input-label">{t('duties.policy.interval')}</span>
          <input type="number" className="input w-full" min={7} max={366} value={reviewInterval}
            onChange={e => setReviewInterval(Number(e.target.value))} />
        </label>
        <label className="block">
          <span className="input-label">{t('duties.policy.inactive')}</span>
          <input type="number" className="input w-full" min={7} max={730} value={inactive}
            onChange={e => setInactive(Number(e.target.value))} />
        </label>
        {/* Emergency changes (issue #831): how many in 30 days, and how long another person has to approve one. */}
        <label className="block">
          <span className="input-label">{t('duties.policy.emergencyCap')}</span>
          <input type="number" className="input w-full" min={0} max={10} value={emergencyCap}
            onChange={e => setEmergencyCap(Number(e.target.value))} />
        </label>
        <label className="block">
          <span className="input-label">{t('duties.policy.emergencyHours')}</span>
          <input type="number" className="input w-full" min={4} max={168} value={emergencyHours}
            onChange={e => setEmergencyHours(Number(e.target.value))} />
        </label>
      </div>
      <p className="text-xs text-fg-muted">{t('duties.policy.emergencyHint')}</p>
      <button type="submit" className="btn-primary btn-sm" disabled={change.isPending}>{t('duties.policy.save')}</button>
    </form>
  )
}

function SoloException({ policy, change }: { policy: SodPolicy; change: Change }) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')

  if (policy.solo_exception) {
    return (
      <div className="space-y-2 rounded-md border border-warning/40 bg-warning-subtle p-3 text-base">
        <p className="flex items-center gap-1.5 font-medium text-warning">
          <ShieldAlert size={14} aria-hidden="true" className="flex-shrink-0" />
          {policy.solo_in_force ? t('duties.solo.inForce') : t('duties.solo.notInForce', { count: policy.approvers })}
        </p>
        <p className="text-fg">{t('duties.solo.reason', { reason: policy.solo_reason ?? '', by: policy.solo_granted_by ?? '—' })}</p>
        <button type="button" className="btn-tool border border-surface-700" disabled={change.isPending}
          onClick={() => change.mutate({ kind: 'withdraw' })}>{t('duties.solo.withdraw')}</button>
      </div>
    )
  }
  if (!policy.solo_eligible) {
    return <p className="text-xs text-fg-muted">{t('duties.solo.unavailable', { count: policy.approvers })}</p>
  }
  return (
    <form
      className="space-y-2"
      aria-label={t('duties.solo.title')}
      onSubmit={e => {
        e.preventDefault()
        if (reason.trim().length >= 10) change.mutate({ kind: 'grant', reason: reason.trim() }, { onSuccess: () => setReason('') })
      }}
    >
      <h3 className="text-sm font-semibold text-fg">{t('duties.solo.title')}</h3>
      <p className="text-xs text-fg-muted">{t('duties.solo.hint')}</p>
      <label className="block">
        <span className="input-label">{t('duties.solo.reasonLabel')}</span>
        <textarea className="input w-full" rows={2} maxLength={500} value={reason} onChange={e => setReason(e.target.value)} />
      </label>
      <button type="submit" className="btn-tool border border-surface-700" disabled={reason.trim().length < 10 || change.isPending}>
        {t('duties.solo.grant')}
      </button>
    </form>
  )
}

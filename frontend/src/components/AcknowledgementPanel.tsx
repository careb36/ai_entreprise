import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CircleCheck, Hourglass, ShieldAlert, TriangleAlert } from 'lucide-react'
import {
  ACKNOWLEDGEMENT_KINDS, DEFAULT_DAYS, DURATIONS, MIN_REASON, inForce, useAcknowledgements,
  useRecordAcknowledgement, useWithdrawAcknowledgements, type Acknowledgement, type AcknowledgementKind,
  type AcknowledgementState,
} from '../services/acknowledgements'
import { errorDetail } from '../services/api'
import { parseUtc } from '../lib/utcTime'
import { Button, Disclosure, Field, LoadError, LoadingRows, Panel, SavedNote, Select, StatusBadge, Textarea } from './ui'

const DAY = 24 * 60 * 60 * 1000

function useDate() {
  const { i18n } = useTranslation()
  const format = new Intl.DateTimeFormat(i18n.language, { dateStyle: 'long' })
  return (value: string | number) => format.format(typeof value === 'number' ? value : parseUtc(value))
}

/**
 * What an Owner accepts so that the company's sprints run with a weaker
 * guarantee (issue #966): each kind the configuration needs, the one the form
 * above is about to choose (`choosingHost`) and any still in force. An Owner
 * records it with a reason and an end, renews it and withdraws it; everybody
 * else reads it. The backend decides what is needed and when one ends soon.
 */
export function AcknowledgementPanel({ companyId, isOwner, choosingHost }: {
  companyId: number
  isOwner: boolean
  choosingHost: boolean
}) {
  const { t } = useTranslation()
  const state = useAcknowledgements(companyId)
  if (state.isLoading) return <LoadingRows rows={1} label={t('acknowledgement.loading')} />
  if (state.isError) return <LoadError onRetry={() => state.refetch()}>{errorDetail(state.error)}</LoadError>
  if (!state.data) return null
  const data = state.data
  const kinds = ACKNOWLEDGEMENT_KINDS.filter(kind =>
    data.required.includes(kind) || (kind === 'host_sandbox' && choosingHost) || inForce(data, kind).length > 0)
  if (kinds.length === 0) return null
  return (
    <>
      {kinds.map(kind => <KindPanel key={kind} companyId={companyId} kind={kind} state={data} isOwner={isOwner} />)}
    </>
  )
}

function KindPanel({ companyId, kind, state, isOwner }: {
  companyId: number
  kind: AcknowledgementKind
  state: AcknowledgementState
  isOwner: boolean
}) {
  const { t } = useTranslation()
  const date = useDate()
  const active = inForce(state, kind)
  const current: Acknowledgement | undefined = active[0]
  const needed = state.required.includes(kind)
  const past = state.history.filter(row => row.kind === kind && !row.in_force)
  return (
    <Panel title={<span className="flex items-center gap-1.5"><ShieldAlert size={13} aria-hidden="true" className="text-fg-muted" />{t(`acknowledgement.${kind}.title`)}</span>}>
      <div className="space-y-3 p-3 text-sm text-fg">
        <p>{t(`acknowledgement.${kind}.accepts`)}</p>
        {current ? (
          <div className="space-y-1">
            <StatusBadge icon={current.expires_soon ? Hourglass : CircleCheck} tone={current.expires_soon ? 'warning' : 'success'}
              label={t(current.expires_soon ? 'acknowledgement.endsSoon' : 'acknowledgement.inForce', { date: date(current.expires_at) })} />
            <p className="text-xs text-fg-muted">
              {t('acknowledgement.recordedBy', { name: current.recorded_by, date: date(current.recorded_at) })}
            </p>
            <p className="break-words text-xs text-fg">{t('acknowledgement.reasonGiven', { reason: current.reason })}</p>
            {current.expires_soon && <p className="text-xs text-warning">{t('acknowledgement.renewBefore')}</p>}
            {!needed && <p className="text-xs text-fg-muted">{t('acknowledgement.notNeeded')}</p>}
          </div>
        ) : (
          <p className="flex items-start gap-1.5 text-xs text-warning">
            <TriangleAlert size={13} aria-hidden="true" className="mt-px flex-shrink-0" />
            {t(needed ? 'acknowledgement.missing' : 'acknowledgement.willBeNeeded')}
          </p>
        )}
        {isOwner
          ? <OwnerForm companyId={companyId} kind={kind} active={active} />
          : <p className="text-xs text-fg-muted">{t('acknowledgement.ownerOnly')}</p>}
        {past.length > 0 && (
          <Disclosure variant="inline" summary={t('acknowledgement.history', { count: past.length })}>
            <ul className="space-y-2 text-xs">
              {past.map(row => (
                <li key={row.id}>
                  <p className="text-fg-muted">
                    {t('acknowledgement.recordedBy', { name: row.recorded_by, date: date(row.recorded_at) })}
                    {' '}{row.withdrawn_at
                      ? t('acknowledgement.withdrawnBy', { name: row.withdrawn_by, date: date(row.withdrawn_at) })
                      : t('acknowledgement.endedOn', { date: date(row.expires_at) })}
                  </p>
                  <p className="break-words text-fg">{row.reason}</p>
                </li>
              ))}
            </ul>
          </Disclosure>
        )}
      </div>
    </Panel>
  )
}

function OwnerForm({ companyId, kind, active }: { companyId: number; kind: AcknowledgementKind; active: Acknowledgement[] }) {
  const { t } = useTranslation()
  const date = useDate()
  const record = useRecordAcknowledgement(companyId)
  const withdraw = useWithdrawAcknowledgements(companyId)
  const [reason, setReason] = useState('')
  const [days, setDays] = useState(DEFAULT_DAYS)
  const [tried, setTried] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const short = reason.trim().length < MIN_REASON
  const renewing = active.length > 0
  const busy = record.isPending || withdraw.isPending
  const failure = record.error ?? withdraw.error

  const submit = () => {
    setTried(true)
    if (short || busy) return
    withdraw.reset()
    record.mutate({ kind, reason: reason.trim(), days }, { onSuccess: () => { setReason(''); setTried(false) } })
  }

  return (
    <div className="space-y-3 border-t border-surface-700 pt-3">
      <form className="space-y-3" noValidate aria-label={t(`acknowledgement.${kind}.title`)}
        onSubmit={event => { event.preventDefault(); submit() }}>
        <Field label={t('acknowledgement.reason')} hint={t('acknowledgement.reasonHint')} required
          error={tried && short ? t('acknowledgement.reasonShort', { count: MIN_REASON }) : undefined}>
          <Textarea rows={2} maxLength={2000} value={reason} onChange={event => setReason(event.target.value)} />
        </Field>
        <Field label={t('acknowledgement.duration')} hint={t('acknowledgement.endsOn', { date: date(Date.now() + days * DAY) })}>
          <Select className="w-40" value={days} onChange={event => setDays(Number(event.target.value))}>
            {DURATIONS.map(value => <option key={value} value={value}>{t('acknowledgement.days', { count: value })}</option>)}
          </Select>
        </Field>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" variant="primary" loading={record.isPending} disabled={busy}>
            {t(renewing ? 'acknowledgement.renew' : 'acknowledgement.record')}
          </Button>
          {renewing && !confirming && (
            <Button type="button" disabled={busy} onClick={() => setConfirming(true)}>{t('acknowledgement.withdraw')}</Button>
          )}
          {record.isSuccess && !withdraw.isSuccess && <SavedNote>{t('acknowledgement.recorded')}</SavedNote>}
          {withdraw.isSuccess && <SavedNote>{t('acknowledgement.withdrawn')}</SavedNote>}
        </div>
      </form>
      {renewing && confirming && (
        <div role="group" aria-label={t('acknowledgement.withdraw')} className="flex flex-wrap items-center gap-2">
          <p className="text-xs text-warning">{t('acknowledgement.withdrawConfirm')}</p>
          <Button size="sm" variant="danger" loading={withdraw.isPending} disabled={busy}
            onClick={() => { record.reset(); withdraw.mutate(active.map(row => row.id), { onSettled: () => setConfirming(false) }) }}>
            {t('acknowledgement.withdrawYes')}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>{t('common.cancel')}</Button>
        </div>
      )}
      {failure && <p role="alert" className="text-xs text-danger">{errorDetail(failure)}</p>}
    </div>
  )
}

import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Ban, CheckCircle2, ShieldAlert, Snowflake, Undo2 } from 'lucide-react'
import { useUpdateBacklogItem } from '../hooks/useQueries'
import { errorDetail, type BacklogItem } from '../services/api'
import { ACCEPT_COMMENT, SEND_BACK_PREFIX, SEND_BACK_REASON_MAX } from '../lib/sendBack'
import { ServerText } from './ServerText'
import { Button, Field, Textarea } from './ui'

/**
 * What a person can do for a task that waits for one (issue #793, phase 6):
 * send it back to work with a reason the agent reads, or accept a high-risk
 * delivery QA approved. Before, a blocked task's page offered only "Edit
 * task": unblocking it meant finding it again in the Review inbox. The same
 * notes as the inbox's (`lib/sendBack.ts`), so the backend reads them alike.
 * A task an operator froze is released by the operator, not from here.
 */
export function useTaskUnblock(task: BacklogItem, canManage: boolean) {
  const sendBack = useUpdateBacklogItem()
  const accept = useUpdateBacklogItem()
  const [asking, setAsking] = useState(false)
  const hold = task.observed?.hold?.kind
  const riskHold = hold === 'risk_hold'
  const frozen = hold === 'frozen'
  const blocked = task.status === 'blocked' || riskHold
  return {
    task,
    blocked,
    frozen,
    riskHold,
    available: canManage && blocked && !frozen,
    asking,
    setAsking,
    sendBack,
    accept,
    pending: sendBack.isPending || accept.isPending,
  }
}

type Unblock = ReturnType<typeof useTaskUnblock>

/** The header's buttons: Accept (a high-risk delivery only) and Send back to work. */
export function UnblockActions({ unblock }: { unblock: Unblock }) {
  const { t } = useTranslation()
  if (!unblock.available) return null
  const { task, accept, riskHold, pending } = unblock
  return (
    <>
      {riskHold && (
        <Button variant="primary" icon={CheckCircle2} loading={accept.isPending} disabled={pending}
          onClick={() => accept.mutate({ itemId: task.id, data: { status: 'done', comment: ACCEPT_COMMENT } })}>
          {t('inbox.accept', { defaultValue: 'Accept' })}
        </Button>
      )}
      <Button variant={riskHold ? 'secondary' : 'primary'} icon={Undo2} disabled={pending || unblock.asking}
        aria-expanded={unblock.asking} onClick={() => unblock.setAsking(true)}>
        {t('inbox.sendBack', { defaultValue: 'Send back to work' })}
      </Button>
    </>
  )
}

/**
 * Under the header of a blocked task: why it waits (the backend's reading of
 * its record), and the send-back form once the header's button opened it.
 */
export function UnblockPanel({ unblock }: { unblock: Unblock }) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')
  const reasonRef = useRef<HTMLTextAreaElement>(null)
  const { task, sendBack, accept, asking, setAsking, pending } = unblock
  useEffect(() => { if (asking) reasonRef.current?.focus() }, [asking])
  if (!unblock.blocked) return null
  const why = task.observed?.hold?.reason
  const kind = task.observed?.hold?.kind
  const personDecides = unblock.available && !unblock.riskHold && kind === 'person'
  const Icon = unblock.frozen ? Snowflake : unblock.riskHold ? ShieldAlert : Ban
  const heading = unblock.frozen ? t('taskUnblock.frozen')
    : unblock.riskHold ? t('taskUnblock.riskHold')
    : kind && t(`taskUnblock.kinds.${kind}`, { defaultValue: '' }) ? t(`taskUnblock.kinds.${kind}`)
    : task.observed?.waits_for_person ? t('taskUnblock.waitsForPerson') : t('taskUnblock.blocked')

  return (
    <section aria-label={t('taskUnblock.label')} className="rounded-lg border border-danger/30 bg-danger-subtle px-4 py-3">
      <p className="flex items-center gap-1.5 text-sm font-semibold text-fg">
        <Icon size={16} aria-hidden="true" className={unblock.riskHold || unblock.frozen ? 'text-warning' : 'text-danger'} />
        {heading}
      </p>
      {personDecides && <p className="mt-1 text-sm text-fg">{t('taskUnblock.nextStep')}</p>}
      {/* The platform's reason in the interface language; a reason with no code, as recorded. */}
      {why && (
        <p className="mt-1 whitespace-pre-wrap break-words text-sm text-fg-muted">
          <span className="font-medium">{t('taskUnblock.recordedReason')}</span> <ServerText message={task.observed?.hold ?? {}} stored={why} block />
        </p>
      )}
      {sendBack.isError && (
        <p role="alert" className="mt-2 text-sm text-danger">
          {t('inbox.sendBackError', { message: errorDetail(sendBack.error), defaultValue: 'Could not send it back: {{message}}' })}
        </p>
      )}
      {accept.isError && (
        <p role="alert" className="mt-2 text-sm text-danger">
          {t('inbox.acceptError', { message: errorDetail(accept.error), defaultValue: 'Could not accept it: {{message}}' })}
        </p>
      )}
      {unblock.available && asking && (
        <form className="mt-3 space-y-2" aria-label={t('taskUnblock.formLabel')}
          onSubmit={event => {
            event.preventDefault()
            if (!reason.trim()) return
            sendBack.mutate(
              { itemId: task.id, data: { status: 'todo', comment: SEND_BACK_PREFIX + reason.trim() } },
              { onSuccess: () => { setAsking(false); setReason('') } },
            )
          }}>
          <Field label={t('inbox.sendBackReason', { defaultValue: 'What should the agent change? It reads this before its next attempt.' })}>
            <Textarea ref={reasonRef} value={reason} onChange={event => setReason(event.target.value)} rows={3} maxLength={SEND_BACK_REASON_MAX} />
          </Field>
          <div className="flex flex-wrap gap-2">
            <Button type="submit" variant="primary" icon={Undo2} loading={sendBack.isPending} disabled={pending || !reason.trim()}>
              {t('inbox.sendBackConfirm', { defaultValue: 'Send back with this reason' })}
            </Button>
            <Button variant="ghost" disabled={pending} onClick={() => { setAsking(false); setReason('') }}>
              {t('common.cancel')}
            </Button>
          </div>
        </form>
      )}
    </section>
  )
}

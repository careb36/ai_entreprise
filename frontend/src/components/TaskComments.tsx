import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CircleX, MessageSquarePlus, Plus, RotateCcw } from 'lucide-react'
import { useCurrentRole, useUpdateBacklogItem } from '../hooks/useQueries'
import { errorDetail, type BacklogItem } from '../services/api'
import { Button, CountPill, Disclosure, EmptyPanel, Field, Panel, Textarea } from './ui'
import { commentAuthor } from '../lib/commentAuthor'
import { ServerText } from './ServerText'

/** The thread's comments a person wrote (author ``user``), newest last. */
export function personComments(task: BacklogItem) {
  return (task.comments ?? []).filter(comment => comment.author === 'user' && comment.text?.trim())
}

/** A task a person can discard: no worker holds it (services/loop/board_moves.py). */
export const DISCARDABLE: BacklogItem['status'][] = ['todo', 'blocked']

/**
 * A person's comments on a task, and the form a Manager writes one with
 * (`PATCH /v1/backlog/{id}`). The same text is the reason when the task is
 * discarded; a discarded task can be reopened to To do, which starts it.
 * The form stays closed until wanted (issue #793, phase 6), so the comments
 * and the conversation read first; it starts open on a discarded task, whose
 * one way forward is Reopen.
 */
export function TaskComments({ task }: { task: BacklogItem }) {
  const { t } = useTranslation()
  const role = useCurrentRole()
  const canManage = role === 'Owner' || role === 'Manager'
  const update = useUpdateBacklogItem()
  const [text, setText] = useState('')
  const comments = personComments(task)
  const trimmed = text.trim()
  const discarded = task.status === 'discarded'

  const send = (data: { comment?: string; status?: string }) =>
    update.mutate({ itemId: task.id, data }, { onSuccess: () => setText('') })

  const form = (
      <Disclosure variant="inline" icon={Plus} defaultOpen={discarded}
        summary={t(DISCARDABLE.includes(task.status) ? 'taskComments.openFormDiscardable' : 'taskComments.formLabel')}>
        <form
          className="space-y-2"
          aria-label={t('taskComments.formLabel')}
          onSubmit={event => { event.preventDefault(); if (trimmed) send({ comment: trimmed }) }}
        >
          <Field label={t('taskComments.label')} hint={DISCARDABLE.includes(task.status) ? t('taskComments.discardHelp') : undefined}>
            <Textarea
              value={text}
              onChange={event => setText(event.target.value)}
              rows={3}
              maxLength={4000}
              placeholder={t('taskComments.placeholder')}
            />
          </Field>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" size="sm" disabled={update.isPending || !trimmed}>
              {t('taskComments.add')}
            </Button>
            {DISCARDABLE.includes(task.status) && (
              <Button
                size="sm"
                variant="ghost"
                icon={CircleX}
                disabled={update.isPending || !trimmed}
                title={trimmed ? undefined : t('taskComments.discardNeedsReason')}
                onClick={() => send({ status: 'discarded', comment: trimmed })}
              >
                {t('taskComments.discard')}
              </Button>
            )}
            {discarded && (
              <Button
                size="sm"
                icon={RotateCcw}
                disabled={update.isPending}
                onClick={() => send(trimmed ? { status: 'todo', comment: trimmed } : { status: 'todo' })}
              >
                {t('taskComments.reopen')}
              </Button>
            )}
          </div>
          {update.isError && <p role="alert" className="text-sm text-danger">{errorDetail(update.error)}</p>}
        </form>
      </Disclosure>
  )

  // Nothing said yet: one line, which is the way to say it.
  if (comments.length === 0 && !discarded) {
    return canManage
      ? <section aria-label={t('taskComments.title')} className="panel px-3 py-2.5">{form}</section>
      : <EmptyPanel icon={MessageSquarePlus} title={t('taskComments.title')} note={t('taskComments.empty')} />
  }

  return (
    <Panel
      title={<span className="flex items-center gap-1.5"><MessageSquarePlus size={14} aria-hidden="true" className="text-fg-muted" />{t('taskComments.title')}</span>}
      count={comments.length > 0 ? <CountPill count={comments.length} label={t('taskComments.count', { count: comments.length })} /> : undefined}>
      {discarded && (
        <p className="flex items-center gap-1.5 border-b border-border px-3 py-2 text-sm text-fg-muted">
          <CircleX size={14} aria-hidden="true" className="text-fg-subtle" /> {t('taskComments.discardedNote')}
        </p>
      )}
      {comments.length === 0 ? (
        <p className="px-3 py-3 text-sm text-fg-muted">{t('taskComments.empty')}</p>
      ) : (
        <ul className="data-list" aria-label={t('taskComments.listLabel')}>
          {comments.map((comment, index) => (
            <li key={`${comment.created_at}-${index}`} className="px-3 py-2">
              <p className="whitespace-pre-wrap text-sm text-fg"><ServerText message={comment} stored={comment.text} block /></p>
              <p className="text-meta mt-0.5 tabular-nums">
                {commentAuthor(comment, t)}
                {comment.created_at && ` · ${comment.created_at.replace('T', ' ').slice(0, 16)}`}
              </p>
            </li>
          ))}
        </ul>
      )}
      {canManage && (
        <div className="border-t border-border px-3 py-2.5">{form}</div>
      )}
    </Panel>
  )
}

import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { ArrowRight, MessagesSquare } from 'lucide-react'
import { useAgentMessages } from '../hooks/useQueries'
import { MESSAGE_KINDS, type AgentMessage, type MessageKind } from '../services/api'
import { SkeletonBlock } from './Skeleton'
import { MarkdownText } from './MarkdownText'
import { commentAuthor } from '../lib/commentAuthor'
import { serverText } from '../lib/serverText'
import { notesNotInMessages, type ThreadComment } from '../lib/threadNotes'
import { ServerText } from './ServerText'

const KIND_STYLES: Record<MessageKind, string> = {
  question: 'border-info/40 text-info',
  answer: 'border-info/40 text-info',
  handoff: 'border-surface-600 text-fg',
  request: 'border-warning/40 text-warning',
  decision: 'border-success/40 text-success',
  escalation: 'border-danger/40 text-danger',
  retrospective: 'border-accent/40 text-accent',
  proposal: 'border-accent/40 text-accent',
}
const LONG_BODY = 400
// While work is moving, new messages appear without a reload.
const REFRESH_MS = 10_000

/**
 * The conversation between the company's agents: who said what to whom, in
 * order. Messages are what roles said (claims); the evidence pages show what
 * was verified.
 */
export function Conversation({ companyId, sprintId, taskId, live = false, comments }: {
  companyId: number
  sprintId?: number
  taskId?: number
  live?: boolean
  /**
   * A task's board comments: the ones no message already says (a system
   * note, a carry-over) join the thread in time order, so the task page has
   * one conversation instead of a Conversation and a Timeline that repeat it.
   */
  comments?: ThreadComment[]
}) {
  const { t, i18n } = useTranslation()
  const [kind, setKind] = useState<MessageKind | ''>('')
  const query = useAgentMessages(
    companyId,
    {
      ...(sprintId !== undefined ? { sprint_id: sprintId } : {}),
      ...(taskId !== undefined ? { backlog_item_id: taskId } : {}),
      ...(kind ? { kind } : {}),
    },
    live ? REFRESH_MS : false,
  )
  const messages = query.data?.messages ?? []
  const perTask = taskId !== undefined
  // A kind filter shows messages of that kind only, never the notes.
  const notes = comments && !kind ? notesNotInMessages(comments, messages.map(message => message.body)) : []
  const entries: Entry[] = [
    ...messages.map(message => ({ type: 'message' as const, at: message.created_at ?? '', message })),
    ...notes.map(note => ({ type: 'note' as const, at: note.created_at, note })),
  ].sort((a, b) => a.at.localeCompare(b.at))

  return (
    <section aria-labelledby={perTask ? 'task-conversation-title' : 'conversation-title'} className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1">
          <h2 id={perTask ? 'task-conversation-title' : 'conversation-title'}
            className="flex items-center gap-1.5 text-sm font-semibold text-fg">
            <MessagesSquare size={13} aria-hidden="true" /> {t('conversation.title', { defaultValue: 'Conversation' })}
          </h2>
          <p className="text-xs text-fg-muted">
            {t('conversation.claimsNote', { defaultValue: 'What the roles said to each other. The evidence shows what was verified.' })}
          </p>
        </div>
        {!perTask && (
          <label className="text-xs text-fg-muted">
            <span className="mr-2">{t('conversation.kindFilter', { defaultValue: 'Show' })}</span>
            <select value={kind} onChange={e => setKind(e.target.value as MessageKind | '')} className="select control-sm w-auto pr-7">
              <option value="">{t('conversation.allKinds', { defaultValue: 'All messages' })}</option>
              {MESSAGE_KINDS.map(value => (
                <option key={value} value={value}>{t(`conversation.kinds.${value}`)}</option>
              ))}
            </select>
          </label>
        )}
      </div>

      {query.isLoading && (
        <div role="status" aria-label={t('conversation.loading', { defaultValue: 'Loading the conversation…' })}>
          <SkeletonBlock className="h-16" />
        </div>
      )}
      {query.isError && (
        <div role="alert" className="alert-error flex flex-wrap items-center gap-2 text-base">
          <span>{t('conversation.error', { defaultValue: 'Could not load the conversation.' })}</span>
          <button type="button" onClick={() => query.refetch()} className="underline">{t('common.retry')}</button>
        </div>
      )}
      {/* While the messages load, nothing is listed: the notes are deduplicated against
          them, so showing the notes first would show a line twice for a moment. When the
          messages fail, the notes the task already carries stay readable under the error. */}
      {!query.isLoading && !query.isError && entries.length === 0 && (
        <p className="text-base text-fg-muted">
          {kind
            ? t('conversation.emptyKind', { defaultValue: 'No messages of this kind yet.' })
            : t('conversation.empty', { defaultValue: 'No messages yet. They appear as the roles hand work to each other.' })}
        </p>
      )}
      {!query.isLoading && entries.length > 0 && (
        <ol className="space-y-2">
          {entries.map((entry, index) => entry.type === 'message'
            ? <MessageItem key={`m-${entry.message.id}`} message={entry.message} showTask={!perTask} />
            : <NoteItem key={`n-${index}`} note={entry.note} language={i18n.language} />)}
        </ol>
      )}
    </section>
  )
}

type Entry =
  | { type: 'message'; at: string; message: AgentMessage }
  | { type: 'note'; at: string; note: ThreadComment }

/** A long text cut at `LONG_BODY` with the button that shows the rest. */
function useLongText(text: string) {
  const { t } = useTranslation()
  const [expanded, setExpanded] = useState(false)
  const long = text.length > LONG_BODY
  return {
    body: long && !expanded ? `${text.slice(0, LONG_BODY)}…` : text,
    toggle: long && (
      <button type="button" aria-expanded={expanded} onClick={() => setExpanded(value => !value)} className="mt-1 text-xs text-fg-muted underline">
        {expanded ? t('conversation.showLess', { defaultValue: 'Show less' }) : t('conversation.showMore', { defaultValue: 'Show more' })}
      </button>
    ),
  }
}

/** A board comment no message repeats: who wrote it, when, and the text. */
function NoteItem({ note, language }: { note: ThreadComment; language: string }) {
  const { t } = useTranslation()
  const stored = note.text.trim().replace(/\n{3,}/g, '\n\n')
  const { text, quote } = serverText(note, stored)
  const { body, toggle } = useLongText(quote ?? text)
  return (
    <li className="panel border-dashed p-3">
      <div className="mb-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
        <span className="font-semibold text-fg">{commentAuthor(note, t)}</span>
        <span className="rounded-full border border-border-strong px-2 py-0.5 text-xs font-semibold text-fg-muted">
          {t('conversation.note')}
        </span>
        <time dateTime={note.created_at} className="ml-auto text-fg-muted">{new Date(note.created_at).toLocaleString(language)}</time>
      </div>
      <p className="whitespace-pre-wrap break-words text-base text-fg">
        {quote ? <ServerText message={note} stored={stored} block cut={() => body} /> : body}
      </p>
      {toggle}
    </li>
  )
}

function MessageItem({ message, showTask }: { message: AgentMessage; showTask: boolean }) {
  const { t, i18n } = useTranslation()
  // What the platform wrote (a gate's message, a handoff, the retrospective) has a code; a role's words show as said.
  const { text, quote } = serverText(message, message.body)
  const { body, toggle } = useLongText(quote ?? text)
  const recipient = message.to_role ?? t('conversation.team', { defaultValue: 'the team' })

  return (
    <li className="panel border-dashed p-3">
      <div className="mb-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
        <span className="font-semibold text-fg">{message.from_name}</span>
        {message.from_name !== message.from_role && <span className="text-fg-muted">{message.from_role}</span>}
        <ArrowRight size={12} className="text-fg-muted" aria-label={t('conversation.to', { defaultValue: 'to' })} />
        <span className="text-fg">{recipient}</span>
        <span className={`rounded-full border px-2 py-0.5 text-xs font-semibold ${KIND_STYLES[message.kind] ?? KIND_STYLES.handoff}`}>
          {t(`conversation.kinds.${message.kind}`, { defaultValue: message.kind })}
        </span>
        {message.created_at && (
          <time dateTime={message.created_at} className="ml-auto text-fg-muted">
            {new Date(message.created_at).toLocaleString(i18n.language)}
          </time>
        )}
      </div>
      {showTask && message.task_title && message.sprint_id !== null && message.backlog_item_id !== null && (
        <Link to={`/sprints/${message.sprint_id}/tasks/${message.backlog_item_id}`}
          className="mb-1 block truncate text-xs text-accent hover:underline">
          {message.task_title}
        </Link>
      )}
      {quote
        ? <p className="break-words text-base text-fg"><ServerText message={message} stored={message.body} block cut={() => body} /></p>
        : <MarkdownText text={body} className="text-base text-fg" />}
      {toggle}
    </li>
  )
}

import type { ServerText } from './serverText'

/** A task's board comment, as the board returns it. */
export interface ThreadComment extends ServerText {
  author: string
  text: string
  created_at: string
  by?: string | null
  identified?: boolean
}

// A worker's marker before its text ("ARCHITECT_CONSULTED: …"), which the message does not repeat.
const MARKER = /^[A-Z][A-Z0-9_]+:\s*/

function normalise(text: string): string {
  return text.replace(MARKER, '').replace(/\s+/g, ' ').trim().toLowerCase()
}

/**
 * The board comments a task's conversation does not already say (issue #793):
 * the worker writes most of its messages twice, once as a message between
 * roles and once as a comment on the task, so showing both lists repeated
 * each line. A comment is kept when no message's text holds it and it holds
 * no message's text (a system note, a carry-over); a person's comment is left
 * to the Comments panel, which shows it with its form.
 */
export function notesNotInMessages(comments: ThreadComment[], messageBodies: string[]): ThreadComment[] {
  const bodies = messageBodies.map(normalise).filter(Boolean)
  return comments.filter(comment => {
    if (comment.author === 'user') return false
    const text = normalise(comment.text ?? '')
    if (!text) return false
    // A comment that only wraps a message (a marker, a few words) repeats it; one that says
    // much more than the message (a carry-over quoting an escalation) is kept.
    return !bodies.some(body => body.includes(text) || (body.length >= 20 && text.includes(body) && text.length <= body.length + 40))
  })
}

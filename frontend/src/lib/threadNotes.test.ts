import { describe, expect, it } from 'vitest'
import { notesNotInMessages } from './threadNotes'

const at = '2026-12-01T03:27:00Z'
const ESCALATION = 'Pre-review quality gate failed after 2 rework(s) — blocked for manual triage: Too short (99 words, minimum 180)'

describe('notesNotInMessages', () => {
  it('drops a comment a message already says, its marker aside', () => {
    const comments = [
      { author: 'Architect', text: 'ARCHITECT_CONSULTED: Reuse the existing module layout and test the empty input first.', created_at: at },
      { author: 'Quality gate', text: ESCALATION, created_at: at },
    ]
    expect(notesNotInMessages(comments, ['Reuse the existing module layout and test the empty input first.', ESCALATION])).toEqual([])
  })

  it('keeps a comment that says much more than the message it quotes', () => {
    const carry = { author: 'System', text: `Carried over from task 3 ("Sprint 1"), which was blocked: ${ESCALATION} Brief for the next attempt: write the full document.`, created_at: at }
    expect(notesNotInMessages([carry], [ESCALATION])).toEqual([carry])
  })

  it("leaves a person's comment to the Comments panel, and a short message proves nothing", () => {
    const person = { author: 'user', text: 'Looks fine.', created_at: at, by: 'Pat' }
    const note = { author: 'System', text: 'Queued again after the window opened: ok', created_at: at }
    expect(notesNotInMessages([person, note], ['ok'])).toEqual([note])
  })
})

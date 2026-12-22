import { describe, expect, it } from 'vitest'
import { isWaiting } from './reviewComments'
import type { ReviewComment } from '../services/runReviews'

const comment: ReviewComment = {
  id: 1, agent_run_id: 7, path: 'a.py', line: 3, side: 'new', body: 'x', author_name: 'ana', review_id: null,
  created_at: '2026-12-01T10:00:00Z', resolved_at: null, source: 'github', external_id: 'github:review_comment:1',
  external_url: null, external_state: null,
}

describe('isWaiting', () => {
  it('waits until a review carries it or it is resolved here or on its forge', () => {
    expect(isWaiting(comment)).toBe(true)
    expect(isWaiting({ ...comment, external_resolved: null })).toBe(true) // an older daemon said nothing
    expect(isWaiting({ ...comment, external_resolved: true })).toBe(false)
    expect(isWaiting({ ...comment, resolved_at: '2026-12-02T10:00:00Z' })).toBe(false)
    expect(isWaiting({ ...comment, review_id: 4 })).toBe(false)
    expect(isWaiting({ ...comment, external_outdated: true, external_author_type: 'bot' })).toBe(true)
  })
})

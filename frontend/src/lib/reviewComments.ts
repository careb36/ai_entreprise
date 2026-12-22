/** What a run's review comments say about themselves, apart from how they are shown. */
import type { ReviewComment } from '../services/runReviews'

/**
 * Whether a comment still waits for a review: no review carried it, and it
 * was resolved neither here nor on its forge (issue #920).
 */
export function isWaiting(comment: ReviewComment): boolean {
  return comment.review_id === null && !comment.resolved_at && !comment.external_resolved
}

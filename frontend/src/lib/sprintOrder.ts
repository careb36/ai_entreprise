/**
 * The order of the Sprints list: the sprints running now, then those that wait
 * for something (paused, planned, a failed integration, a blocked task), then
 * the rest. Within each group the API's newest-first order stays. A cancelled
 * sprint waits for nobody: stopping it is what blocked its open tasks.
 */
import type { SprintSummary } from '../services/api'
import { shownSprintStatus } from './sprintStatus'

const RUNNING = new Set(['active', 'needs_split'])
const WAITING = new Set(['paused', 'planned', 'integrating', 'integration_failed'])

function rank(sprint: SprintSummary): number {
  const status = shownSprintStatus(sprint.status, sprint.integration_state)
  if (RUNNING.has(status)) return 0
  if (WAITING.has(status) || (sprint.blocked > 0 && status !== 'cancelled')) return 1
  return 2
}

export function attentionFirst<T extends SprintSummary>(sprints: T[]): T[] {
  // Array.prototype.sort is stable.
  return [...sprints].sort((a, b) => rank(a) - rank(b))
}

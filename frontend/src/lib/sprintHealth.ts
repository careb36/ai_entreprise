/** What the sprint's health label says, read from the board's observed counts. */
export type HealthState = 'noTasks' | 'blocked' | 'nothingDone' | 'onTrack'

export interface HealthReading {
  state: HealthState
  /** The tone of the label: a blocked task always needs a person's attention. */
  tone: 'warn' | 'accent' | 'neutral'
}

/**
 * The words beside the backend's health score, from the board's counts, never
 * from the score alone: a sprint with a blocked task is never called healthy,
 * whatever number the score reached (issue #793; the score is 100 less up to
 * 40 for the blocked share and 10 while nothing is done, so half the tasks
 * blocked with one done still scores 80).
 */
export function readHealth({ total, done, blocked }: { total: number; done: number; blocked: number }): HealthReading {
  if (total === 0) return { state: 'noTasks', tone: 'neutral' }
  if (blocked > 0) return { state: 'blocked', tone: 'warn' }
  if (done === 0) return { state: 'nothingDone', tone: 'neutral' }
  return { state: 'onTrack', tone: 'accent' }
}

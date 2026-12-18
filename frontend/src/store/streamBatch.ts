import { parseTimestamp } from '../lib/kanban'

/**
 * Batching of a high-frequency stream into the store (issue #928).
 *
 * The Glassroom's stream delivers one event per message, and after every
 * (re)connection the backend replays the sprint's history: hundreds or
 * thousands of events at once. Publishing each into the store notifies every
 * subscriber, and so renders the Glassroom, once per event. The events are
 * queued instead and published together once per animation frame, the rule
 * DeepSeek Harness states as "streaming publication is batched"
 * (docs/defensive-patterns/conversation-and-session.md, MIT): the
 * high-frequency path never publishes immediately, a structural change
 * (a disconnection) may.
 */

/**
 * The longest a queued event waits when no animation frame comes: a hidden
 * tab runs none, and a test environment may not either.
 */
export const STREAM_FLUSH_FALLBACK_MS = 50

export interface FrameBatcher<T> {
  /** Queue *item*; the queue is published within a frame. */
  push: (item: T) => void
  /** Publish what is queued now (nothing when the queue is empty). */
  flush: () => void
  /** Forget what is queued, unpublished. */
  drop: () => void
  /** How many items wait. */
  size: () => number
}

/**
 * A queue that hands its items, in the order they were pushed, to *publish*
 * once per animation frame, or after *fallbackMs* when no frame comes first.
 */
export function createFrameBatcher<T>(
  publish: (items: T[]) => void,
  fallbackMs: number = STREAM_FLUSH_FALLBACK_MS,
): FrameBatcher<T> {
  let queue: T[] = []
  let frame: number | null = null
  let timer: ReturnType<typeof setTimeout> | null = null

  const cancel = () => {
    if (frame !== null && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(frame)
    if (timer !== null) clearTimeout(timer)
    frame = null
    timer = null
  }

  const flush = () => {
    cancel()
    if (queue.length === 0) return
    const items = queue
    queue = []
    publish(items)
  }

  const schedule = () => {
    if (timer !== null) return
    if (typeof requestAnimationFrame === 'function') frame = requestAnimationFrame(flush)
    timer = setTimeout(flush, fallbackMs)
  }

  return {
    push: (item) => {
      queue.push(item)
      schedule()
    },
    flush,
    drop: () => {
      cancel()
      queue = []
    },
    size: () => queue.length,
  }
}

interface Timed {
  timestamp: string
}

/**
 * *messages* with every one of *batch* in the place its own time gives it, as
 * inserting them one by one in arrival order would: equal times keep the
 * arrival order. When every time is readable it is one stable sort of the
 * batch and one merge; otherwise each is inserted in turn into one copy.
 */
export function mergeByTime<M extends Timed>(messages: M[], batch: M[]): M[] {
  if (batch.length === 0) return messages
  const batchTimes = batch.map(m => parseTimestamp(m.timestamp))
  const listTimes = messages.map(m => parseTimestamp(m.timestamp))
  if (batchTimes.some(t => t === null) || listTimes.some(t => t === null)) {
    return insertEachByTime(messages, listTimes, batch, batchTimes)
  }
  const order = batch.map((_, i) => i).sort((a, b) => (batchTimes[a] as number) - (batchTimes[b] as number) || a - b)
  const merged: M[] = []
  let i = 0
  let j = 0
  while (i < messages.length || j < order.length) {
    // An existing message stays before a new one of the same time.
    if (j === order.length || (i < messages.length && (listTimes[i] as number) <= (batchTimes[order[j]] as number))) {
      merged.push(messages[i])
      i += 1
    } else {
      merged.push(batch[order[j]])
      j += 1
    }
  }
  return merged
}

function insertEachByTime<M extends Timed>(
  messages: M[], listTimes: (number | null)[], batch: M[], batchTimes: (number | null)[],
): M[] {
  const merged = [...messages]
  const times = [...listTimes]
  batch.forEach((message, k) => {
    const at = batchTimes[k]
    let index = merged.length
    if (at !== null) {
      while (index > 0) {
        const before = times[index - 1]
        if (before === null || before <= at) break
        index -= 1
      }
    }
    merged.splice(index, 0, message)
    times.splice(index, 0, at)
  })
  return merged
}

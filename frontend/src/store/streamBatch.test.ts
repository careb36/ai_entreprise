import { afterEach, describe, expect, it, vi } from 'vitest'
import { insertByTime, type AgentMessage } from './agentStore'
import { STREAM_FLUSH_FALLBACK_MS, createFrameBatcher, mergeByTime } from './streamBatch'

function message(id: string, timestamp: string): AgentMessage {
  return { id, timestamp, agent: 'Dev', content: id, type: 'message' }
}

/** A small deterministic generator, so a failure can be replayed. */
function random(seed: number) {
  let state = seed
  return () => {
    state = (state * 1103515245 + 12345) % 2 ** 31
    return state / 2 ** 31
  }
}

function times(next: () => number, count: number, unreadable: number): AgentMessage[] {
  return Array.from({ length: count }, (_, i) => {
    const roll = next()
    // Repeated minutes make ties; some times cannot be read at all.
    const timestamp = roll < unreadable ? 'not a time' : new Date(Date.UTC(2026, 9, 1, 10, Math.floor(roll * 20))).toISOString()
    return message(`m${i}`, timestamp)
  })
}

describe('mergeByTime', () => {
  it.each([[0], [0.1]])('places a batch exactly as one-by-one insertion would (unreadable share %s)', (unreadable) => {
    const next = random(42)
    for (let round = 0; round < 50; round += 1) {
      const existing = times(next, 30, unreadable).reduce<AgentMessage[]>((list, m) => insertByTime(list, m), [])
      const batch = times(next, 40, unreadable).map(m => ({ ...m, id: `new-${m.id}` }))
      const oneByOne = batch.reduce((list, m) => insertByTime(list, m), existing)
      expect(mergeByTime(existing, batch).map(m => m.id)).toEqual(oneByOne.map(m => m.id))
    }
  })

  it('returns the same list for an empty batch', () => {
    const list = [message('a', '2026-10-01T10:00:00Z')]
    expect(mergeByTime(list, [])).toBe(list)
  })
})

describe('createFrameBatcher', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('publishes in push order once, on the frame or the fallback, whichever comes first', async () => {
    vi.useFakeTimers()
    const frames: FrameRequestCallback[] = []
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => frames.push(callback))
    vi.stubGlobal('cancelAnimationFrame', vi.fn())
    const publish = vi.fn()
    const batcher = createFrameBatcher<number>(publish)
    batcher.push(1)
    batcher.push(2)
    expect(frames).toHaveLength(1)
    expect(batcher.size()).toBe(2)
    frames[0](0)
    expect(publish).toHaveBeenCalledExactlyOnceWith([1, 2])
    // The fallback was cancelled with the frame.
    await vi.advanceTimersByTimeAsync(STREAM_FLUSH_FALLBACK_MS)
    expect(publish).toHaveBeenCalledTimes(1)
  })

  it('flushes now, and drops without publishing', () => {
    vi.useFakeTimers()
    const publish = vi.fn()
    const batcher = createFrameBatcher<string>(publish)
    batcher.flush()
    expect(publish).not.toHaveBeenCalled()
    batcher.push('kept')
    batcher.flush()
    expect(publish).toHaveBeenCalledExactlyOnceWith(['kept'])
    batcher.push('dropped')
    batcher.drop()
    vi.advanceTimersByTime(STREAM_FLUSH_FALLBACK_MS * 2)
    expect(publish).toHaveBeenCalledTimes(1)
    expect(batcher.size()).toBe(0)
  })
})

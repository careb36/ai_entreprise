import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { waitFor } from '@testing-library/react'
import { useAgentStore } from './agentStore'
import { useAuthStore } from './useAuthStore'
import { MAX_MESSAGES } from '../lib/constants'
import { STREAM_FLUSH_FALLBACK_MS } from './streamBatch'

// The history replay that follows every (re)connection, measured: how many
// times the store tells its subscribers (each a render of the Glassroom) that
// it changed while 2,000 replayed events arrive at once (issue #928).

const REPLAYED = 2_000
const TASKS = 20

class FakeEventSource {
  static opened: FakeEventSource[] = []
  onopen: (() => void) | null = null
  onmessage: ((event: MessageEvent) => void) | null = null
  onerror: (() => void) | null = null
  close = vi.fn()
  constructor(public url: string) {
    FakeEventSource.opened.push(this)
  }
}

/** The backend replays task by task, so the times jump back at each task. */
function replay(): Record<string, unknown>[] {
  const perTask = REPLAYED / TASKS
  const events: Record<string, unknown>[] = []
  for (let task = 0; task < TASKS; task += 1) {
    for (let n = 0; n < perTask; n += 1) {
      const minute = n * TASKS + task
      events.push({
        type: 'message', semantic_type: 'task.history_comment', source: 'history',
        event_id: `history-${task}-${n}`, agent: n % 2 ? 'QA' : 'Developer',
        role: n % 2 ? 'QA' : 'Developer', task_id: task, task: `Task ${task}`,
        message: `Comment ${n}`,
        timestamp: new Date(Date.UTC(2026, 9, 1, 10, 0) + minute * 60_000).toISOString(),
      })
    }
  }
  return events
}

describe('Glassroom history replay', () => {
  beforeEach(() => {
    FakeEventSource.opened = []
    vi.stubGlobal('EventSource', FakeEventSource)
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ ticket: 't' }) })))
    useAuthStore.setState({ expiresAt: Date.now() + 60_000 })
  })

  afterEach(() => {
    useAgentStore.getState().disconnect()
    vi.unstubAllGlobals()
    useAuthStore.getState().logout()
  })

  it('tells its subscribers once per frame, not once per event, and keeps the newest in time order', async () => {
    useAgentStore.getState().connect('7')
    await waitFor(() => expect(FakeEventSource.opened).toHaveLength(1))
    const source = FakeEventSource.opened[0]

    let notifications = 0
    const unsubscribe = useAgentStore.subscribe(() => { notifications += 1 })
    const started = performance.now()
    for (const event of replay()) source.onmessage?.({ data: JSON.stringify(event) } as MessageEvent)
    await waitFor(() => expect(useAgentStore.getState().messages).toHaveLength(MAX_MESSAGES))
    const elapsed = performance.now() - started
    unsubscribe()

    console.info(`replay of ${REPLAYED} events: ${notifications} store notifications, ${elapsed.toFixed(0)} ms`)
    const times = useAgentStore.getState().messages.map(m => Date.parse(m.timestamp))
    expect(times).toEqual([...times].sort((a, b) => a - b))
    // The newest MAX_MESSAGES of the whole replay, whatever order it came in.
    expect(times[times.length - 1] - times[0]).toBe((MAX_MESSAGES - 1) * 60_000)
    expect(notifications).toBeLessThanOrEqual(2)
  })

  async function connected(): Promise<FakeEventSource> {
    useAgentStore.getState().connect('7')
    await waitFor(() => expect(FakeEventSource.opened.length).toBeGreaterThan(0))
    return FakeEventSource.opened[FakeEventSource.opened.length - 1]
  }

  function deliver(source: FakeEventSource, id: string, minute = 0) {
    const event = {
      type: 'message', agent: 'Dev', role: 'Dev', task: 'Login form', message: id, event_id: id,
      timestamp: new Date(Date.UTC(2026, 9, 1, 10, minute)).toISOString(),
    }
    source.onmessage?.({ data: JSON.stringify(event) } as MessageEvent)
  }

  it('shows a single live event within a frame, even when no frame comes', async () => {
    const source = await connected()
    vi.useFakeTimers()
    try {
      // A hidden tab runs no animation frame: the fallback timer publishes.
      vi.stubGlobal('requestAnimationFrame', undefined)
      deliver(source, 'live-1')
      expect(useAgentStore.getState().messages).toHaveLength(0)
      await vi.advanceTimersByTimeAsync(STREAM_FLUSH_FALLBACK_MS)
      expect(useAgentStore.getState().messages.map(m => m.eventId)).toEqual(['live-1'])
      expect(useAgentStore.getState().agentStates.Dev?.fsmState).toBe('active')
    } finally {
      vi.useRealTimers()
    }
  })

  it('publishes on the next animation frame, once for everything queued', async () => {
    const source = await connected()
    const frames: FrameRequestCallback[] = []
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => frames.push(callback))
    vi.stubGlobal('cancelAnimationFrame', () => {})
    let notifications = 0
    const unsubscribe = useAgentStore.subscribe(() => { notifications += 1 })
    deliver(source, 'b', 2)
    deliver(source, 'a', 1)
    deliver(source, 'a', 1)
    expect(frames).toHaveLength(1)
    frames[0](0)
    unsubscribe()
    expect(notifications).toBe(1)
    // In time order, the repeated id once.
    expect(useAgentStore.getState().messages.map(m => m.eventId)).toEqual(['a', 'b'])
  })

  it('shows what arrived before the connection dropped without waiting for the reconnection', async () => {
    const source = await connected()
    deliver(source, 'before-drop')
    source.onerror?.()
    expect(useAgentStore.getState().messages.map(m => m.eventId)).toEqual(['before-drop'])
  })

  it('keeps what arrived before leaving the view', async () => {
    const source = await connected()
    deliver(source, 'before-leaving')
    useAgentStore.getState().disconnect()
    expect(useAgentStore.getState().messages.map(m => m.eventId)).toEqual(['before-leaving'])
  })

  it('drops what the previous connection queued when a new one clears the feed', async () => {
    const source = await connected()
    deliver(source, 'old-sprint')
    useAgentStore.getState().connect('8')
    await new Promise(resolve => setTimeout(resolve, STREAM_FLUSH_FALLBACK_MS * 2))
    expect(useAgentStore.getState().messages).toEqual([])
  })
})

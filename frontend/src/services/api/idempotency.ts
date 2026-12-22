// The `Idempotency-Key` of a creation (backend `routers/idempotent.py`): the
// server does a request with a key once, and a repeat gets the first result.

/** One UUID; `crypto.randomUUID` is missing on a page served over plain HTTP. */
function uuid(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-')
}

/** What a person means to create, once, however many times the form is sent. */
export interface Intention {
  /** The key for *content*: the same until the content changes or it is `done`. */
  keyFor: (content: unknown) => string
  /** It was created: the next request is another intention, even with the same content. */
  done: () => void
}

export function newIntention(): Intention {
  let held: { content: string; key: string } | null = null
  return {
    keyFor(content) {
      const sent = JSON.stringify(content)
      if (held?.content !== sent) held = { content: sent, key: uuid() }
      return held.key
    },
    done() {
      held = null
    },
  }
}

export const IDEMPOTENCY_HEADER = 'Idempotency-Key'

/** The header as the IETF draft writes it: a quoted string. No key, no header. */
export function idempotencyHeaders(key?: string): Record<string, string> {
  return key ? { [IDEMPOTENCY_HEADER]: `"${key}"` } : {}
}

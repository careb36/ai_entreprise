// The sentence a person reads for a failed request: the server's own reason
// when its answer carries one, else a translated sentence for the status.
import i18n from '../../i18n'

/** What a status means when the server gave no reason. It claims nothing the client does not know. */
export function statusText(status: number): string {
  const key = `apiErrors.status.${status}`
  if (i18n.exists(key)) return i18n.t(key)
  return status >= 500 ? i18n.t('apiErrors.server', { status }) : i18n.t('apiErrors.unexpected', { status })
}

/**
 * A request that got no answer. For a write the outcome is unknown: the
 * server may have done it, so the sentence says to look before repeating it.
 * A write sent with an `Idempotency-Key` is `repeatable`: the server answers a
 * repeat with the first result, so the sentence says to send it again as it is.
 */
export function unansweredText(cause: 'timeout' | 'network', kind: 'read' | 'write' | 'repeatable'): string {
  if (kind === 'read') return cause === 'timeout' ? i18n.t('apiErrors.timeout') : i18n.t('apiErrors.network')
  if (kind === 'repeatable') return cause === 'timeout' ? i18n.t('apiErrors.timeoutRepeatable') : i18n.t('apiErrors.networkRepeatable')
  return cause === 'timeout' ? i18n.t('apiErrors.timeoutWrite') : i18n.t('apiErrors.networkWrite')
}

/** A request refused, or not sent, because the caller has asked too often. */
export function limitedText(seconds: number): string {
  return i18n.t('apiErrors.limited', { count: seconds })
}

export function sessionUncheckedText(): string {
  return i18n.t('apiErrors.sessionUnchecked')
}

const SHOWN_FIELDS = 5
/** Answers that name no reason (FastAPI's own, `exception_handlers.py`): the translated sentence says as much. */
const NO_REASON = new Set(['internal server error', 'not found'])

/** A 422's list of fields (FastAPI's `loc` and `msg`) as one line: `company_name: Field required; …`. */
function validationText(errors: unknown[]): string | undefined {
  const lines = errors.flatMap(error => {
    const { loc, msg } = (error ?? {}) as { loc?: unknown; msg?: unknown }
    if (typeof msg !== 'string' || !msg) return []
    // The first part says where in the request it was (body, query, path): not the person's concern.
    const field = Array.isArray(loc) ? loc.slice(1).join('.') : ''
    return [field ? `${field}: ${msg}` : msg]
  })
  if (lines.length === 0) return undefined
  const more = lines.length - SHOWN_FIELDS
  const shown = lines.slice(0, SHOWN_FIELDS).join('; ')
  return more > 0 ? `${shown}; ${i18n.t('apiErrors.moreFields', { count: more })}` : shown
}

/** The reason in an answer's `detail`: text, `{message, …}` or a 422's list; undefined when it has none. */
export function reasonIn(detail: unknown): string | undefined {
  if (typeof detail === 'string') return detail && !NO_REASON.has(detail.toLowerCase()) ? detail : undefined
  if (Array.isArray(detail)) return validationText(detail)
  // Some endpoints answer with {message, ...} (e.g. GitHub rate limits).
  const { message, code } = (detail ?? {}) as { message?: unknown; code?: unknown }
  if (code === 'idempotency_in_progress') return i18n.t('apiErrors.stillRunning')
  return typeof message === 'string' && message ? message : undefined
}

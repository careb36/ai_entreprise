// The sentence a person reads for a failed request: the server's own reason
// when its answer carries one (worded here from its code), else a translated
// sentence for the status.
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

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

/** Parameters whose value is one of the platform's own words, by the keys its label may have: a state or a role, a forge policy, a field. */
const LABELS: Record<string, string[]> = {
  ...Object.fromEntries(['status', 'expected', 'target', 'role', 'own', 'relation_state', 'action', 'state', 'point'].map(name => [name, ['apiErrors.value.*']])),
  ...Object.fromEntries(['forge_policy', 'needed_policy', 'forge_limit'].map(name => [name, ['forgePolicy.*.label']])),
  field: ['apiErrors.field.*', 'companyLimits.field.*', 'manager.policy.limits.*'],
  rule: ['manager.policy.rules.*'],
  wanted: ['workflows.lifecycle.*'],
  given: ['workflows.lifecycle.*'],
  filter_field: ['taskViews.field.*'],
  operator: ['taskViews.op.*'],
  band: ['models.policy.band.*'],
}

/** *value* by its label, when *name* has labels and one of them is this value's. */
function labelled(name: string, value: string | number): string | number {
  const id = String(value).replace(/\./g, '_')
  const key = /^\w+$/.test(id) ? LABELS[name]?.map(at => at.replace('*', id)).find(at => i18n.exists(at)) : undefined
  return key ? i18n.t(key) : value
}

/** How a list reads, when not with commas (`JOINED_BY` in `refusals.py`). */
const joiner = (name: string) =>
  name === 'problems' ? '; ' : name === 'steps' ? ' → ' : name === 'schemes' ? ` ${i18n.t('apiErrors.or')} ` : ', '

/** One value of a refusal as text: another refusal is worded too, a list is joined; undefined for anything else. */
function valueText(name: string, value: unknown): string | number | undefined {
  if (typeof value === 'string' || typeof value === 'number') return labelled(name, value)
  if (Array.isArray(value)) {
    const items = value.map(item => valueText(name, item))
    return items.includes(undefined) ? undefined : items.join(joiner(name))
  }
  if (!isRecord(value)) return undefined
  return refusalText(value.code, value.params) ?? (typeof value.detail === 'string' ? value.detail : undefined)
}

/**
 * The words of *key* with *params*, or undefined when this build has none or
 * the answer lacks a value they name (another version's server): the caller
 * then shows the server's own sentence.
 */
function worded(key: string, params: Record<string, unknown>): string | undefined {
  if (!i18n.exists(key)) return undefined
  const names = [...i18n.t(key, { skipInterpolation: true }).matchAll(/\{\{(\w+)\}\}/g)].map(([, name]) => name)
  const values: Record<string, string | number> = {}
  for (const name of names) {
    const value = valueText(name, params[name])
    if (value === undefined) return undefined
    values[name] = value
  }
  return i18n.t(key, values)
}

/** A refusal's code (`services/contracts/refusals.py`) in the interface language; undefined for one with no words here. */
function refusalText(code: unknown, params: unknown): string | undefined {
  if (typeof code !== 'string' || !/^\w+$/.test(code)) return undefined
  return worded(`apiErrors.refusal.${code}`, isRecord(params) ? params : {})
}

/** A reason inside an answer (a validator's list) by its code, else *sentence*, the server's own. */
export function codedText(item: { code?: unknown; params?: unknown }, sentence: string): string {
  return refusalText(item.code, item.params) ?? sentence
}

/** The commonest kinds of a 422 (pydantic's `type`), by the words that say them (`apiErrors.invalid`). */
const KINDS: [RegExp, string][] = [
  [/^int_/, 'int'],
  [/^(float|decimal)_|^finite_number$/, 'float'],
  [/^bool_/, 'bool'],
  [/^string_type$/, 'string'],
  [/^date(time)?_/, 'date'],
  [/^list_type$/, 'list'],
  [/^(dict|model|model_attributes)_type$/, 'object'],
  [/^(literal_error|enum)$/, 'choice'],
  [/^string_pattern_mismatch$/, 'pattern'],
  [/^extra_forbidden$/, 'extra'],
  [/^json_invalid$/, 'json'],
]

/** Where the field is, by its label on the forms: `Tasks › 2 › Title`; a field with no label keeps its name. */
function fieldText(loc: unknown): string {
  if (!Array.isArray(loc)) return ''
  // The first part says where in the request it was (body, query, path): not the person's concern.
  return loc.slice(1).map(part => {
    if (typeof part === 'number') return String(part + 1)
    const label = `apiErrors.field.${part}`
    return /^\w+$/.test(String(part)) && i18n.exists(label) ? i18n.t(label) : String(part)
  }).join(' › ')
}

function kindText(type: unknown, field: string, params: Record<string, unknown>): string | undefined {
  if (typeof type !== 'string' || !field) return undefined
  // At least one character is what a form calls a required field.
  const empty = type === 'string_too_short' && params.min_length === 1
  const kind = empty ? 'missing' : KINDS.find(([pattern]) => pattern.test(type))?.[1] ?? type
  if (!/^\w+$/.test(kind)) return undefined
  const expected = typeof params.expected === 'string'
    ? params.expected.replace(/ or (?='[^']*'$)/, ` ${i18n.t('apiErrors.or')} `)
    : undefined
  return worded(`apiErrors.invalid.${kind}`, { ...params, field, expected })
}

/** A 422's list of fields as one line: `Company name: this field is required; …`. */
function validationText(errors: unknown[]): string | undefined {
  const lines = errors.flatMap(error => {
    const { loc, msg, type, code, params } = isRecord(error) ? error : {}
    const field = fieldText(loc)
    const words = refusalText(code, params) ?? kindText(type, field, isRecord(params) ? params : {})
    if (words) return [words]
    if (typeof msg !== 'string' || !msg) return []
    return [field ? `${field}: ${msg}` : msg]
  })
  if (lines.length === 0) return undefined
  const more = lines.length - SHOWN_FIELDS
  const shown = lines.slice(0, SHOWN_FIELDS).join('; ')
  return more > 0 ? `${shown}; ${i18n.t('apiErrors.moreFields', { count: more })}` : shown
}

/**
 * The reason in an answer, in the interface language when it has a code this
 * build has words for: beside a text `detail` (*body*'s `code` and `params`)
 * or inside an object one. Else the server's own text (`detail`, `{message,
 * …}`, a 422's list), and undefined when there is none: never a raw object.
 */
export function reasonIn(detail: unknown, body?: unknown): string | undefined {
  if (typeof detail === 'string') {
    const { code, params } = isRecord(body) ? body : {}
    return refusalText(code, params) ?? (detail && !NO_REASON.has(detail.toLowerCase()) ? detail : undefined)
  }
  if (Array.isArray(detail)) return validationText(detail)
  // Some endpoints answer with {message, ...} (e.g. GitHub rate limits).
  const { message, code } = (detail ?? {}) as { message?: unknown; code?: unknown }
  if (code === 'idempotency_in_progress') return i18n.t('apiErrors.stillRunning')
  return refusalText(code, detail) ?? (typeof message === 'string' && message ? message : undefined)
}

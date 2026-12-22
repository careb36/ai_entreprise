import type { VerificationCheck } from '../services/api'
import { NOTHING_TO_CHECK, shownOutcome } from './verificationDiff'

/**
 * Fields a passing check fills when it still has something for a person to
 * read. The Verifier records many checks that never refute (where the code
 * ran, the standards' findings, what it could not count), and their outcome
 * is `pass` whatever they found.
 */
const NOTED_LISTS = [
  'findings', 'blocks', 'matches', 'missed', 'removed', 'sent_back', 'skipped', 'shrinks', 'uncounted', 'excepted', 'unjudged',
  'modified_unread', 'not_delivered', 'daemon_refused',
  'undeclared_imports', 'unchecked_dependencies', 'signature_mismatches', 'test_first_imports',
] as const

function hasRows(value: unknown): boolean {
  return Array.isArray(value) && value.length > 0
}

/** Rows with a result of their own (security probe items, company standards, command runs) that did not all pass. */
function hasUnpassedRow(value: unknown, key: 'status' | 'outcome'): boolean {
  return Array.isArray(value) && value.some(row => {
    const result = (row as Record<string, unknown> | null)?.[key]
    return typeof result === 'string' && result !== 'pass'
  })
}

/**
 * Whether a passing check carries something a person should read, so it is
 * never folded away with the plain passes: a finding, a hold, a part it did
 * not check or measure. It reads the check's recorded fields only, never its
 * sentence, and it changes no outcome: the verdict stays the server's.
 */
export function passNeedsReading(check: VerificationCheck): boolean {
  const record = check as VerificationCheck & Record<string, unknown>
  const counts = record.counts as { passed?: number | null; skipped?: number | null } | null | undefined
  return record.finding === true
    || record.held === true
    || record.basis === 'supplied'
    || record.observed === false
    || record.signatures_observed === false
    || record.planted === 0
    || record.tier === 'high'
    || Boolean(record.imports_skipped)
    || Number(record.unchecked_imports ?? 0) > 0
    || NOTED_LISTS.some(key => hasRows(record[key]))
    || hasUnpassedRow(record.items, 'status')
    || hasUnpassedRow(record.entries, 'outcome')
    || (check.calls ?? []).some(call => call.is_error || call.outcome === 'unknown')
    // A test run whose count of passed tests is unknown or zero, or that skipped some.
    || (check.name === 'tests_run' && (!counts?.passed || Number(counts.skipped ?? 0) > 0))
}

export interface CheckGroups {
  /** Not a pass: refuted, unverifiable, or an outcome this client does not know. */
  open: VerificationCheck[]
  /** A pass that carries something to read. */
  noted: VerificationCheck[]
  /** A plain pass; an older record's too, which does not say whether it had anything to check. */
  passed: VerificationCheck[]
  /** It passed because there was nothing to compare: not a pass to count. */
  empty: VerificationCheck[]
}

export function groupChecks(checks: readonly VerificationCheck[]): CheckGroups {
  const groups: CheckGroups = { open: [], noted: [], passed: [], empty: [] }
  for (const check of checks) {
    if (check.outcome !== 'pass') groups.open.push(check)
    else if (shownOutcome(check) === NOTHING_TO_CHECK) groups.empty.push(check)
    else if (passNeedsReading(check)) groups.noted.push(check)
    else groups.passed.push(check)
  }
  return groups
}

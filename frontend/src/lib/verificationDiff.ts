/**
 * What changed between two verifications of one run (issue #793, phase 6).
 * The history used to repeat every check of every verification; a person
 * looking for "what did re-verifying change?" had to compare two blocks of
 * text by eye. This reads the checks by name and returns only the outcomes
 * that moved, the checks that appeared and the ones that went away. Pure:
 * the outcomes are the Verifier's, this only lines them up.
 */

import type { ServerText } from './serverText'

export interface CheckLike extends ServerText {
  name: string
  outcome: string
  observation?: string
  nothing_to_check?: boolean
}

/** A pass that had nothing to compare, as the server recorded it: shown and counted apart from the passes. */
export const NOTHING_TO_CHECK = 'nothing'

/** The outcome a person reads: the Verifier's, with an empty pass told apart. */
export function shownOutcome(check: CheckLike): string {
  return check.outcome === 'pass' && check.nothing_to_check === true ? NOTHING_TO_CHECK : check.outcome
}

export type CheckChange =
  | { kind: 'changed'; name: string; from: string; to: string; observation?: string; message?: ServerText }
  | { kind: 'added'; name: string; to: string; observation?: string; message?: ServerText }
  | { kind: 'removed'; name: string; from: string }

/** The outcomes a person reads first: what failed, then what could not be checked, then what passed, then what had nothing to check. */
export const OUTCOME_ORDER = ['refuted', 'unverifiable', 'pass', NOTHING_TO_CHECK] as const

function rank(outcome: string): number {
  const index = (OUTCOME_ORDER as readonly string[]).indexOf(outcome)
  return index === -1 ? OUTCOME_ORDER.length : index
}

/** The checks with the refuted first, then the unverifiable, then the passes; the Verifier's order within each. */
export function checksBySeverity<T extends CheckLike>(checks: readonly T[]): T[] {
  return checks.map((check, index) => ({ check, index }))
    .sort((a, b) => rank(a.check.outcome) - rank(b.check.outcome) || a.index - b.index)
    .map(({ check }) => check)
}

/** How many checks had each outcome, in the order a person reads them. */
export function outcomeCounts(checks: readonly CheckLike[]): { outcome: string; count: number }[] {
  const counts = new Map<string, number>()
  for (const check of checks) {
    const outcome = shownOutcome(check)
    counts.set(outcome, (counts.get(outcome) ?? 0) + 1)
  }
  return [...counts.entries()]
    .sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
    .map(([outcome, count]) => ({ outcome, count }))
}

/** The code of the check's observation, when it has one. */
const coded = (check: CheckLike) => (check.message_key ? { message: check as ServerText } : {})

/**
 * The changes from `before` to `after`, keyed by check name. A name repeated
 * within one verification is compared occurrence by occurrence, so two checks
 * of one name never hide each other. The result follows `after`'s order, then
 * the removed checks in `before`'s order.
 */
export function diffChecks(before: readonly CheckLike[], after: readonly CheckLike[]): CheckChange[] {
  const keyed = (checks: readonly CheckLike[]) => {
    const seen = new Map<string, number>()
    return checks.map(check => {
      const n = seen.get(check.name) ?? 0
      seen.set(check.name, n + 1)
      return { key: `${check.name}\u0000${n}`, check }
    })
  }
  const old = new Map(keyed(before).map(({ key, check }) => [key, check]))
  const changes: CheckChange[] = []
  const matched = new Set<string>()
  for (const { key, check } of keyed(after)) {
    const previous = old.get(key)
    if (!previous) {
      changes.push({ kind: 'added', name: check.name, to: shownOutcome(check), observation: check.observation, ...coded(check) })
      continue
    }
    matched.add(key)
    if (previous.outcome !== check.outcome) {
      changes.push({ kind: 'changed', name: check.name, from: shownOutcome(previous), to: shownOutcome(check), observation: check.observation, ...coded(check) })
    }
  }
  for (const [key, check] of old) {
    if (!matched.has(key)) changes.push({ kind: 'removed', name: check.name, from: shownOutcome(check) })
  }
  return changes
}

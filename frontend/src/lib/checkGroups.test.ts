import { describe, expect, it } from 'vitest'
import type { VerificationCheck } from '../services/api'
import { groupChecks, passNeedsReading } from './checkGroups'

const pass = (name: string, fields: Record<string, unknown> = {}) =>
  ({ name, outcome: 'pass', observation: '', ...fields }) as VerificationCheck

describe('grouping a verification\'s checks', () => {
  it('keeps whatever is not a pass out of the passed ones, an unknown outcome included', () => {
    const groups = groupChecks([
      pass('artifact_nonempty'),
      { name: 'tests_run', outcome: 'unverifiable', observation: 'not run' },
      { name: 'grounded', outcome: 'refuted', observation: '' },
      { name: 'later', outcome: 'not_run', observation: '' } as unknown as VerificationCheck,
    ])
    expect(groups.open.map(check => check.name)).toEqual(['tests_run', 'grounded', 'later'])
    expect(groups.passed.map(check => check.name)).toEqual(['artifact_nonempty'])
  })

  it.each([
    ['the code ran unisolated', pass('sandbox', { finding: true, isolated: false })],
    ['a standard found something', pass('standards', { findings: [{ standard: 'STD-SEC-3' }] })],
    ['the faults were not measured', pass('planted_faults', { planted: 0 })],
    ['imports were not checked', pass('grounded', { unchecked_imports: 2 })],
    ['dependencies were not looked up', pass('sources', { unchecked_dependencies: ['pypi:x'] })],
    ['the daemon reported no writes', pass('protected_paths', { observed: false })],
    ['a probe item could not be verified', pass('security_probe', { items: [{ status: 'pass' }, { status: 'unverifiable' }] })],
    ['a company standard did not run', pass('company_standards', { entries: [{ outcome: 'not_run' }] })],
    ['the number of tests that passed is unknown', pass('tests_run', { counts: null })],
    ['some tests were skipped', pass('tests_run', { counts: { passed: 3, failed: 0, skipped: 1 } })],
    ['the evidence was supplied by a caller', pass('tests_run', { basis: 'supplied', counts: { passed: 3 } })],
    ['a tool call has no known outcome', pass('tools_used', { calls: [{ server: 's', tool: 't', is_error: false, outcome: 'unknown' }] })],
  ])('never folds a pass away when %s', (_, check) => {
    expect(passNeedsReading(check)).toBe(true)
  })

  it.each([
    pass('artifact_nonempty'),
    pass('tests_run', { counts: { passed: 11, failed: 0, skipped: 0 } }),
    pass('sandbox', { finding: false, isolated: true }),
    pass('tests_removed', { removed: [], skipped: [], uncounted: [], held: false }),
    pass('risk_tier', { tier: 'low', reasons: [] }),
  ])('folds a plain pass: $name', check => {
    expect(passNeedsReading(check)).toBe(false)
  })
})

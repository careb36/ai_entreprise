import { describe, expect, it } from 'vitest'
import { checksBySeverity, diffChecks, outcomeCounts } from './verificationDiff'

const check = (name: string, outcome: string, observation = '') => ({ name, outcome, observation })

describe('verificationDiff', () => {
  it('returns only the outcomes that moved, the new checks and the gone ones', () => {
    const before = [check('artifact_nonempty', 'pass'), check('tests_run', 'unverifiable'), check('risk_tier', 'pass')]
    const after = [check('artifact_nonempty', 'pass'), check('tests_run', 'pass', '3 passed'), check('grounded', 'refuted', 'no such package')]
    expect(diffChecks(before, after)).toEqual([
      { kind: 'changed', name: 'tests_run', from: 'unverifiable', to: 'pass', observation: '3 passed' },
      { kind: 'added', name: 'grounded', to: 'refuted', observation: 'no such package' },
      { kind: 'removed', name: 'risk_tier', from: 'pass' },
    ])
  })

  it('finds no change between two verifications with the same outcomes, whatever their observations say', () => {
    expect(diffChecks([check('tests_run', 'pass', 'a')], [check('tests_run', 'pass', 'b')])).toEqual([])
  })

  it('compares a repeated name occurrence by occurrence', () => {
    const before = [check('smoke', 'pass'), check('smoke', 'pass')]
    const after = [check('smoke', 'pass'), check('smoke', 'refuted')]
    expect(diffChecks(before, after)).toEqual([{ kind: 'changed', name: 'smoke', from: 'pass', to: 'refuted', observation: '' }])
  })

  it('puts the refuted checks first, then the unverifiable, keeping the Verifier order within each', () => {
    const checks = [check('a', 'pass'), check('b', 'unverifiable'), check('c', 'refuted'), check('d', 'pass'), check('e', 'refuted')]
    expect(checksBySeverity(checks).map(c => c.name)).toEqual(['c', 'e', 'b', 'a', 'd'])
  })

  it('counts the outcomes in reading order', () => {
    expect(outcomeCounts([check('a', 'pass'), check('b', 'refuted'), check('c', 'pass')]))
      .toEqual([{ outcome: 'refuted', count: 1 }, { outcome: 'pass', count: 2 }])
  })
})

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import en from './en.json'
import es from './es.json'

/** The codes the server can send, read from its own table (`"gate.text_blocked": ("count", "reason"),`). */
const CONTRACTS = resolve(dirname(fileURLToPath(import.meta.url)), '../../../backend/app/services/contracts')
const TABLE = readFileSync(resolve(CONTRACTS, 'text_codes.py'), 'utf8')
const CODES = [...TABLE.matchAll(/^ {4}"(\w+)\.(\w+)": \(([^)]*)\),$/gm)]
  .map(([, family, name, params]) => ({ family, name, plural: params.includes('"count"') }))

/** The codes of what a verdict did not check: the names in `CODES`, by the value each constant holds. */
const GAPS_SOURCE = readFileSync(resolve(CONTRACTS, 'verdict_gaps.py'), 'utf8')
const GAPS = [...(/^CODES = \(\n([^)]*)^\)/m.exec(GAPS_SOURCE)?.[1] ?? '').matchAll(/^ +([A-Z_]+),$/gm)]
  .map(([, name]) => new RegExp(`^${name} = "(\\w+)"$`, 'm').exec(GAPS_SOURCE)?.[1] ?? name)

/** The codes of a refused request: the keys of `REFUSALS` and `STRUCTURED`. */
const REFUSALS = [...['refusals.py', 'refusals_settings.py', 'refusals_workflows.py'].map(name => readFileSync(resolve(CONTRACTS, name), 'utf8').split('class Refusal(')[0]).join('\n').matchAll(/^ {4}"(\w+)": [("']/gm)].map(([, code]) => code)

describe('why the API refused a request', () => {
  it.each([['en', en], ['es', es]] as const)('has words in %s for every code', (_, resource) => {
    expect(REFUSALS.length).toBeGreaterThan(200)
    expect(Object.keys(resource.apiErrors.refusal).sort()).toEqual([...REFUSALS].sort())
  })
})

describe('what a verdict did not check', () => {
  it.each([['en', en], ['es', es]] as const)('has words in %s for every code', (_, resource) => {
    expect(GAPS.length).toBeGreaterThan(10)
    expect(Object.keys(resource.evidence.gap).sort()).toEqual([...GAPS].sort())
  })
})

describe("the platform's stored texts", () => {
  it("reads the server's codes", () => {
    expect(CODES.length).toBeGreaterThan(100)
  })

  // The backend's own test (tests/test_agent_language.py) runs on a backend change; this one, on a frontend change.
  it.each([['en', en], ['es', es]] as const)('has words in %s for every code', (_, resource) => {
    const words = resource.serverText as Record<string, Record<string, string>>
    const missing = CODES.flatMap(({ family, name, plural }) =>
      (plural ? [`${name}_one`, `${name}_other`] : [name]).filter(key => !words[family]?.[key]).map(key => `${family}.${key}`))
    expect(missing).toEqual([])
  })
})

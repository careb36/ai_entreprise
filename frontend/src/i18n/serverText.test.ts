import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import en from './en.json'
import es from './es.json'

/** The codes the server can send, read from its own table (`"gate.text_blocked": ("count", "reason"),`). */
const TABLE = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../../../backend/app/services/contracts/text_codes.py'), 'utf8')
const CODES = [...TABLE.matchAll(/^ {4}"(\w+)\.(\w+)": \(([^)]*)\),$/gm)]
  .map(([, family, name, params]) => ({ family, name, plural: params.includes('"count"') }))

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

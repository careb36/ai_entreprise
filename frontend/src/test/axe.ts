/**
 * axe-core in the unit tests (issue #844): the engine jest-axe wraps, called
 * directly so no Jest matcher package is needed. It checks a rendered
 * component or page against the WCAG 2.0, 2.1 and 2.2 A and AA rules and
 * axe's best practices, and a test fails on any violation.
 *
 * jsdom has no layout and paints nothing, so the rules that measure the
 * screen are off here: colour contrast (held for every token pair by
 * src/styles/tokens.contrast.test.ts) and target size. The browser audit in
 * the pull request ran them. A component rendered on its own is not a page:
 * the page-level rules (one main landmark, an h1, everything inside a
 * landmark) run only with `page: true`.
 */
import axe, { type Result, type RunOptions } from 'axe-core'

// axe probes icon fonts with a canvas, which jsdom lacks and reports as "Not
// implemented" on every probe; with no canvas, axe skips that probe quietly.
if (typeof HTMLCanvasElement !== 'undefined' && /jsdom/i.test(navigator.userAgent)) {
  HTMLCanvasElement.prototype.getContext = (() => null) as typeof HTMLCanvasElement.prototype.getContext
}

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa', 'best-practice']
const NEEDS_LAYOUT = ['color-contrast', 'color-contrast-enhanced', 'target-size']
const PAGE_ONLY = ['region', 'landmark-one-main', 'page-has-heading-one', 'document-title', 'html-has-lang']

export async function axeViolations(context: Element | Document, { page = false }: { page?: boolean } = {}): Promise<Result[]> {
  const rules: NonNullable<RunOptions['rules']> = {
    // Experimental in axe 4.14, but it is WCAG 2.2 SC 2.5.3 (Label in Name).
    'label-content-name-mismatch': { enabled: true },
  }
  for (const id of NEEDS_LAYOUT) rules[id] = { enabled: false }
  for (const id of PAGE_ONLY) rules[id] = { enabled: page }
  const results = await axe.run(context, { runOnly: { type: 'tag', values: TAGS }, rules, resultTypes: ['violations'] })
  return results.violations
}

/** One line per failing element: the rule, its WCAG criteria, the element and what to fix. */
export function describeViolations(violations: Result[]): string {
  return violations.flatMap(violation => violation.nodes.map(node =>
    `${violation.id} [${violation.tags.filter(tag => /^wcag\d/.test(tag)).join(', ')}] ${node.target.join(' ')}: ${node.failureSummary?.replace(/\s+/g, ' ') ?? violation.help}`,
  )).join('\n')
}

/** Resolves when *context* has no violation, and fails the test with each one listed otherwise. */
export async function expectNoAxeViolations(context: Element | Document, options: { page?: boolean } = {}) {
  const violations = await axeViolations(context, options)
  if (violations.length > 0) throw new Error(`axe found ${violations.length} WCAG violation(s):\n${describeViolations(violations)}`)
}

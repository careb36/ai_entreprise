// @vitest-environment node
/**
 * REQ-1: named page widths instead of a width per page (issue #780).
 *
 * The page widths are a contract between index.css and every page module, so
 * the test reads the sources as text rather than rendering 132 pages: a page
 * that keeps its own `max-w-*` on the container would still render, and no
 * rendered test would notice. Reading the source is the observation that
 * catches the drift this requirement exists to stop.
 *
 * What this file never does: it does not import a page component (a module
 * that touches the network at import time would poison the suite) and it does
 * not check the two-column or dashboard layout — those belong to REQ-2 and
 * REQ-3 and are tested beside their pages.
 */
import * as fs from 'fs'
import * as path from 'path'
import { describe, expect, it } from 'vitest'

const PAGES_DIR = __dirname
const CSS_PATH = path.resolve(__dirname, '../styles/index.css')

/** Every page module under frontend/src/pages, tests and fixtures excluded. */
function pageFiles(): string[] {
  return fs
    .readdirSync(PAGES_DIR)
    .filter(name => name.endsWith('.tsx'))
    .filter(name => !/\.(test|spec)\.tsx$/.test(name))
    .filter(name => !name.startsWith('__'))
    .sort()
}

function readFile(filePath: string): string {
  return fs.readFileSync(filePath, 'utf8')
}

/** The class list of every `className="..."` / `className={'...'}` literal. */
function classAttributeValues(source: string): string[] {
  const values: string[] = []
  const literal = /className=(?:"([^"]*)"|'([^']*)'|\{'([^']*)'\})/g
  let match: RegExpExecArray | null
  while ((match = literal.exec(source)) !== null) {
    values.push(match[1] ?? match[2] ?? match[3] ?? '')
  }
  return values
}

/** The CSS rule body for a selector that stands alone on its own rule. */
function ruleBody(css: string, selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const rule = new RegExp(`(?:^|\\n)\\s*\\${'{'}?${escaped}\\s*\\{([^}]*)\\}`, 'm')
  const match = rule.exec(css)
  if (!match) throw new Error(`no rule found for ${selector}`)
  return match[1]
}

describe('REQ-1.1: every page picks exactly one named page width', () => {
  const pages = pageFiles()
  const widthClasses = ['page-container-reading', 'page-container', 'page-container-full'] as const

  it('finds the page modules to check', () => {
    // A silent empty list would let the suite pass with nothing to inspect.
    expect(pages.length).toBeGreaterThan(30)
    expect(pages).toContain('TaskDetails.tsx')
    expect(pages).toContain('Dashboard.tsx')
  })

  it('no page sets its own max-w-* beside page-container', () => {
    const offenders: string[] = []
    for (const name of pages) {
      const source = readFile(path.join(PAGES_DIR, name))
      if (/page-container max-w-/.test(source)) offenders.push(name)
    }
    expect(offenders).toEqual([])
  })

  it('each page that renders a page container uses exactly one named width', () => {
    const offenders: string[] = []
    for (const name of pages) {
      const source = readFile(path.join(PAGES_DIR, name))
      for (const classes of classAttributeValues(source)) {
        const tokens = classes.split(/\s+/)
        const used = widthClasses.filter(width => tokens.includes(width))
        // page-container-reading also contains page-container as a substring,
        // but tokens are compared whole, so only the reading class counts.
        if (used.length > 1) {
          offenders.push(`${name}: ${used.join(' + ')} in "${classes}"`)
        }
        const hasContainer =
          tokens.includes('page-container') ||
          tokens.includes('page-container-reading') ||
          tokens.includes('page-container-full')
        if (hasContainer) {
          const ownMaxWidth = tokens.filter(token => /^max-w-/.test(token))
          if (ownMaxWidth.length > 0) {
            offenders.push(`${name}: carries ${ownMaxWidth.join(' ')} beside a page width in "${classes}"`)
          }
        }
      }
    }
    expect(offenders).toEqual([])
  })

  it('a computed class list beside a page width carries no max-w-* either', () => {
    // A template literal (`${width} ...`) escapes the literal check above; a
    // cap hidden in one, or in a wrapper's computed class list, is the same
    // drift. Every template-literal className of a page is read whole.
    const offenders: string[] = []
    const template = /className=\{`([^`]*)`\}/g
    for (const name of pages) {
      const source = readFile(path.join(PAGES_DIR, name))
      let match: RegExpExecArray | null
      while ((match = template.exec(source)) !== null) {
        const classes = match[1]
        const namesWidth = /page-container|_WIDTH\[/.test(classes)
        if (namesWidth && /(^|\s|')max-w-(?!full|none)/.test(classes)) offenders.push(`${name}: "${classes}"`)
      }
    }
    expect(offenders).toEqual([])
  })

  it('the sprint page names a width per tab and caps neither the board nor the Live view', () => {
    // The sprint board and the Live view are workspaces (page-container-full);
    // the old shell capped them at 1920px and the other tabs at max-w-6xl.
    const source = readFile(path.join(PAGES_DIR, 'SprintWorkspace.tsx'))
    expect(source).not.toMatch(/max-w-\[1920px\]|max-w-6xl/)
    expect(source).toMatch(/board: 'page-container-full'/)
    expect(source).toMatch(/live: 'page-container-full'/)
    expect(source).toMatch(/overview: 'page-container'/)
    expect(source).toMatch(/analytics: 'page-container'/)
    expect(source).toMatch(/conversation: 'page-container-reading'/)
    expect(source).toMatch(/notes: 'page-container-reading'/)
  })
})

describe('REQ-1.2: index.css defines the three widths once', () => {
  const css = readFile(CSS_PATH)

  it('page-container is capped at max-w-[112rem] and centred with the shared padding', () => {
    const body = ruleBody(css, '.page-container')
    expect(body).toContain('max-w-[112rem]')
    const shared = ruleBody(css, '.page-container-reading')
    expect(shared).toContain('max-w-[56rem]')
  })

  it('the shared gutter keeps mx-auto and the current padding', () => {
    // The three classes share one rule for centring and padding, so the gutter
    // is written once; read it from that grouped selector.
    const grouped = /\.page-container,\s*\n\s*\.page-container-reading,\s*\n\s*\.page-container-full\s*\{([^}]*)\}/m
    const match = grouped.exec(css)
    expect(match).not.toBeNull()
    const body = match?.[1] ?? ''
    expect(body).toContain('mx-auto')
    expect(body).toContain('px-4')
    expect(body).toContain('sm:px-6')
    expect(body).toContain('lg:px-8')
    expect(body).toContain('pt-5')
    expect(body).toContain('pb-24')
  })

  it('page-container-reading is capped at max-w-[56rem]', () => {
    const body = ruleBody(css, '.page-container-reading')
    expect(body).toContain('max-w-[56rem]')
    expect(body).not.toContain('max-w-[112rem]')
  })

  it('page-container-full has no max-w', () => {
    const body = ruleBody(css, '.page-container-full')
    expect(body).not.toMatch(/max-w-/)
  })

  it('no page width keeps the old max-w-7xl cap', () => {
    expect(css).not.toMatch(/\.page-container[\w-]*\s*\{[^}]*max-w-7xl/)
  })
})

import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { STORAGE_KEY_THEME } from './constants'
import { applyTheme, readThemeChoice, resolveTheme, saveThemeChoice, systemPrefersLight } from './theme'

const FRONTEND = join(dirname(fileURLToPath(import.meta.url)), '..', '..')
const INIT_SCRIPT = readFileSync(join(FRONTEND, 'public', 'theme-init.js'), 'utf8')
const INDEX_HTML = readFileSync(join(FRONTEND, 'index.html'), 'utf8')

/** The operating system's answer to `prefers-color-scheme: light`, or no matchMedia at all. */
function systemSays(light: boolean | null) {
  vi.stubGlobal('matchMedia', light === null ? undefined : (query: string) => ({
    matches: query === '(prefers-color-scheme: light)' ? light : false,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
}

function signIn(userId: number) {
  localStorage.setItem('fabrique-auth-storage', JSON.stringify({ state: { user: { user_id: userId, email: 'ana@example.com' } }, version: 0 }))
}

/** Runs public/theme-init.js as the browser does before the first paint, and returns the theme it set. */
function runInitScript(): string | null {
  document.documentElement.removeAttribute('data-theme')
  new Function(INIT_SCRIPT)()
  return document.documentElement.getAttribute('data-theme')
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  document.documentElement.removeAttribute('data-theme')
  document.documentElement.style.colorScheme = ''
})

describe('the theme a choice shows', () => {
  it('follows the system for System and keeps an explicit choice', () => {
    expect(resolveTheme('system', true)).toBe('light')
    expect(resolveTheme('system', false)).toBe('dark')
    expect(resolveTheme('light', false)).toBe('light')
    expect(resolveTheme('dark', true)).toBe('dark')
  })

  it('asks the operating system, and is dark where it cannot ask', () => {
    systemSays(true)
    expect(systemPrefersLight()).toBe(true)
    systemSays(false)
    expect(systemPrefersLight()).toBe(false)
    systemSays(null)
    expect(systemPrefersLight()).toBe(false)
  })

  it('puts the theme on <html> for tokens.css and the browser’s controls', () => {
    applyTheme('light')
    expect(document.documentElement).toHaveAttribute('data-theme', 'light')
    expect(document.documentElement.style.colorScheme).toBe('light')
  })
})

describe('each person’s choice in this browser', () => {
  it('keeps one choice per person, beside the others’', () => {
    expect(saveThemeChoice(7, 'light')).toBe(true)
    expect(saveThemeChoice(8, 'dark')).toBe(true)
    expect(readThemeChoice(7)).toBe('light')
    expect(readThemeChoice(8)).toBe('dark')
    expect(readThemeChoice(9)).toBe('system')
    expect(JSON.parse(localStorage.getItem(STORAGE_KEY_THEME) ?? '{}')).toEqual({ 7: 'light', 8: 'dark' })
  })

  it('is System for nobody signed in, and keeps nothing for them', () => {
    expect(saveThemeChoice(null, 'light')).toBe(false)
    expect(readThemeChoice(null)).toBe('system')
    expect(localStorage.getItem(STORAGE_KEY_THEME)).toBeNull()
  })

  it('reads anything unreadable as System, and writes over it', () => {
    localStorage.setItem(STORAGE_KEY_THEME, '{not json')
    expect(readThemeChoice(7)).toBe('system')
    localStorage.setItem(STORAGE_KEY_THEME, JSON.stringify({ 7: 'sepia' }))
    expect(readThemeChoice(7)).toBe('system')
    localStorage.setItem(STORAGE_KEY_THEME, '[1, 2]')
    expect(saveThemeChoice(7, 'dark')).toBe(true)
    expect(readThemeChoice(7)).toBe('dark')
  })

  it('survives a browser that refuses storage: System on reading, not kept on writing', () => {
    const refusing = {
      getItem: () => { throw new DOMException('denied', 'SecurityError') },
      setItem: () => { throw new DOMException('full', 'QuotaExceededError') },
    } as unknown as Storage
    expect(readThemeChoice(7, refusing)).toBe('system')
    expect(saveThemeChoice(7, 'light', refusing)).toBe(false)
  })
})

describe('the theme before the first paint (public/theme-init.js)', () => {
  it('is loaded in <head>, as a blocking script, before the stylesheet and the app', () => {
    const head = INDEX_HTML.slice(0, INDEX_HTML.indexOf('</head>'))
    expect(head).toMatch(/<script src="\/theme-init\.js"><\/script>/)
    expect(head).not.toMatch(/theme-init\.js"[^>]*\b(async|defer|type="module")/)
    expect(INDEX_HTML.indexOf('theme-init.js')).toBeLessThan(INDEX_HTML.indexOf('src/main.tsx'))
  })

  it('reads the same storage key and auth store the app writes', () => {
    expect(INIT_SCRIPT).toContain(`'${STORAGE_KEY_THEME}'`)
    expect(INIT_SCRIPT).toContain("'fabrique-auth-storage'")
  })

  it('shows the signed-in person’s own choice, whatever the system says', () => {
    systemSays(false)
    signIn(7)
    saveThemeChoice(7, 'light')
    saveThemeChoice(8, 'dark')
    expect(runInitScript()).toBe('light')
    expect(document.documentElement.style.colorScheme).toBe('light')
    systemSays(true)
    signIn(8)
    expect(runInitScript()).toBe('dark')
  })

  it('follows the system for System, for nobody signed in and with no choice made', () => {
    systemSays(true)
    expect(runInitScript()).toBe('light')
    signIn(7)
    expect(runInitScript()).toBe('light')
    saveThemeChoice(7, 'system')
    systemSays(false)
    expect(runInitScript()).toBe('dark')
  })

  it('agrees with readThemeChoice on every stored value', () => {
    signIn(7)
    for (const stored of ['light', 'dark', 'system', 'sepia', null]) {
      localStorage.setItem(STORAGE_KEY_THEME, JSON.stringify({ 7: stored }))
      for (const light of [true, false]) {
        systemSays(light)
        expect(runInitScript(), `${stored}, system light: ${light}`).toBe(resolveTheme(readThemeChoice(7), light))
      }
    }
  })

  it('is dark where storage and matchMedia are both missing, and never throws', () => {
    systemSays(null)
    localStorage.setItem('fabrique-auth-storage', '{broken')
    expect(runInitScript()).toBe('dark')
  })
})

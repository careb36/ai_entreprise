/**
 * The light and dark themes (docs/contexts/frontend.md, Themes): the person's
 * choice, System, Light or Dark, kept per person in this browser, and the
 * theme it resolves to. `public/theme-init.js` reads the same storage before
 * the first paint; `src/lib/theme.test.ts` holds the two to one format.
 */
import { STORAGE_KEY_THEME } from './constants'

export type ThemeChoice = 'system' | 'light' | 'dark'
export type Theme = 'light' | 'dark'

/** In the order Settings offers them; System first, as the default. */
export const THEME_CHOICES: readonly ThemeChoice[] = ['system', 'light', 'dark']

/** The operating system asks for light; anything else (dark, no preference) is dark. */
export const PREFERS_LIGHT_QUERY = '(prefers-color-scheme: light)'

export function isThemeChoice(value: unknown): value is ThemeChoice {
  return value === 'system' || value === 'light' || value === 'dark'
}

/** The theme a choice shows, given whether the operating system prefers light. */
export function resolveTheme(choice: ThemeChoice, systemPrefersLight: boolean): Theme {
  if (choice === 'system') return systemPrefersLight ? 'light' : 'dark'
  return choice
}

type UserId = number | string | null | undefined

/** Each person's choice by user id, as stored; anything unreadable is no choice. */
function storedChoices(storage: Pick<Storage, 'getItem'>): Record<string, unknown> {
  const parsed: unknown = JSON.parse(storage.getItem(STORAGE_KEY_THEME) ?? 'null')
  return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed as Record<string, unknown> : {}
}

/**
 * The person's stored choice, System when they made none, when nobody is
 * signed in, or when the storage cannot be read (a private window, blocked
 * site data).
 */
export function readThemeChoice(userId: UserId, storage: Pick<Storage, 'getItem'> | undefined = globalThis.localStorage): ThemeChoice {
  if (userId === null || userId === undefined || !storage) return 'system'
  try {
    const mine = storedChoices(storage)[String(userId)]
    return isThemeChoice(mine) ? mine : 'system'
  } catch {
    return 'system'
  }
}

/**
 * Keeps the person's choice beside the others'. Returns whether it was
 * stored: when the storage refuses, the choice still holds for this visit.
 */
export function saveThemeChoice(userId: UserId, choice: ThemeChoice, storage: Storage | undefined = globalThis.localStorage): boolean {
  if (userId === null || userId === undefined || !storage) return false
  try {
    let choices: Record<string, unknown>
    try { choices = storedChoices(storage) } catch { choices = {} }
    storage.setItem(STORAGE_KEY_THEME, JSON.stringify({ ...choices, [String(userId)]: choice }))
    return true
  } catch {
    return false
  }
}

/** Whether the operating system asks for light, false where it cannot be asked. */
export function systemPrefersLight(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(PREFERS_LIGHT_QUERY).matches
}

/** Shows a theme: the attribute tokens.css reads, and the browser's own controls. */
export function applyTheme(theme: Theme, root: HTMLElement = document.documentElement): void {
  if (root.getAttribute('data-theme') !== theme) root.setAttribute('data-theme', theme)
  root.style.colorScheme = theme
}

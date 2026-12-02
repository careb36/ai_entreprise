import { create } from 'zustand'
import { applyTheme, readThemeChoice, resolveTheme, saveThemeChoice, systemPrefersLight, type Theme, type ThemeChoice } from '../lib/theme'
import { useAuthStore } from './useAuthStore'

/**
 * The theme the page shows (docs/contexts/frontend.md, Themes): the signed-in
 * person's choice, System, Light or Dark, and what it resolves to now. The
 * first value is what `public/theme-init.js` already put on <html> before
 * the first paint, so nothing changes when the app mounts.
 */
interface ThemeState {
  choice: ThemeChoice
  /** What the choice shows now: System follows the operating system. */
  theme: Theme
  systemPrefersLight: boolean
  /** False when the browser refused to keep the last choice: it holds for this visit only. */
  stored: boolean
  /** The person picks a theme in Settings → Appearance; it is shown at once and kept for them. */
  choose: (choice: ThemeChoice) => void
  /** Another person signed in or out: their own choice. */
  loadFor: (userId: number | null | undefined) => void
  /** The operating system's preference changed. */
  setSystemPrefersLight: (light: boolean) => void
}

function initial() {
  const choice = readThemeChoice(useAuthStore.getState().user?.user_id)
  const light = systemPrefersLight()
  return { choice, systemPrefersLight: light, theme: resolveTheme(choice, light), stored: true }
}

export const useThemeStore = create<ThemeState>()((set, get) => ({
  ...initial(),

  choose: choice => {
    const stored = saveThemeChoice(useAuthStore.getState().user?.user_id, choice)
    set({ choice, stored, theme: resolveTheme(choice, get().systemPrefersLight) })
  },

  loadFor: userId => {
    const choice = readThemeChoice(userId)
    set({ choice, stored: true, theme: resolveTheme(choice, get().systemPrefersLight) })
  },

  setSystemPrefersLight: light => set(state => ({ systemPrefersLight: light, theme: resolveTheme(state.choice, light) })),
}))

// The page follows the store: <html> carries the theme tokens.css reads.
if (typeof document !== 'undefined') {
  applyTheme(useThemeStore.getState().theme)
  useThemeStore.subscribe((state, previous) => {
    if (state.theme !== previous.theme) applyTheme(state.theme)
  })
}

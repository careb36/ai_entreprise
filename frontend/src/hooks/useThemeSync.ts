import { useEffect } from 'react'
import { PREFERS_LIGHT_QUERY } from '../lib/theme'
import { useAuthStore } from '../store/useAuthStore'
import { useThemeStore } from '../store/useThemeStore'

/**
 * Keeps the theme current while the app runs (mounted once, in `App`): the
 * signed-in person's own choice when someone signs in or out, and, while the
 * choice is System, the operating system's light or dark as it changes.
 */
export function useThemeSync(): void {
  const userId = useAuthStore(state => state.user?.user_id)
  const loadFor = useThemeStore(state => state.loadFor)
  const setSystemPrefersLight = useThemeStore(state => state.setSystemPrefersLight)

  useEffect(() => { loadFor(userId) }, [userId, loadFor])

  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const query = window.matchMedia(PREFERS_LIGHT_QUERY)
    const onChange = () => setSystemPrefersLight(query.matches)
    onChange()
    query.addEventListener('change', onChange)
    return () => query.removeEventListener('change', onChange)
  }, [setSystemPrefersLight])
}

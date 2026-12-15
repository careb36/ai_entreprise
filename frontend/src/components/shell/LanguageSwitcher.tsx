import { useTranslation } from 'react-i18next'
import { Globe } from 'lucide-react'
import { STORAGE_KEY_LANG } from '../../lib/constants'

/**
 * Toggles the interface between English and Spanish and remembers the choice.
 * The name starts with the code the button shows ("EN, switch to Spanish"),
 * so a person using speech input can say what they see (WCAG 2.2 SC 2.5.3).
 */
export function LanguageSwitcher() {
  const { t, i18n } = useTranslation()
  const current = (i18n.resolvedLanguage || i18n.language).split('-')[0] === 'es' ? 'es' : 'en'
  const next = current === 'en' ? 'es' : 'en'

  function toggle() {
    i18n.changeLanguage(next)
    try { localStorage.setItem(STORAGE_KEY_LANG, next) } catch { /* the choice lasts this visit */ }
  }

  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={t(`language.toggle.${current}`)}
      className="btn-tool"
    >
      <Globe size={13} aria-hidden="true" />
      {current.toUpperCase()}
    </button>
  )
}

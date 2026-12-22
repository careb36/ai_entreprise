import type { i18n as I18n } from 'i18next'

/** The interface's languages; anything else is shown in English (the fallback). */
const LANGUAGES = ['en', 'es'] as const

/** The language the interface is shown in, as a BCP 47 primary tag: `es-AR` is `es`, an unknown one `en`. */
export function interfaceLanguage(language: string | undefined): string {
  const primary = (language ?? '').split('-')[0].toLowerCase()
  return (LANGUAGES as readonly string[]).includes(primary) ? primary : 'en'
}

/**
 * The interface language of a first visit: the first of the browser's
 * languages, in the person's order, that the interface has; English for none.
 */
export function browserLanguage(preferred: readonly string[] = globalThis.navigator?.languages ?? []): string {
  const primaries = preferred.map(language => language.split('-')[0].toLowerCase())
  return primaries.find(primary => (LANGUAGES as readonly string[]).includes(primary)) ?? 'en'
}

/**
 * Keeps `<html lang>` on the interface's language (WCAG 2.2 SC 3.1.1,
 * Language of Page): a screen reader picks its voice and a browser its
 * hyphenation and translation offer from it, so a person who chose Spanish
 * must not be read the page in an English voice. Set now and on every change.
 */
export function syncDocumentLanguage(instance: I18n): () => void {
  const apply = (language?: string) => {
    if (typeof document === 'undefined') return
    document.documentElement.lang = interfaceLanguage(language ?? instance.resolvedLanguage ?? instance.language)
  }
  apply()
  instance.on('languageChanged', apply)
  return () => instance.off('languageChanged', apply)
}

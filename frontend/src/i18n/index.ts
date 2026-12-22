import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import en from './en.json'
import es from './es.json'
import { browserLanguage, syncDocumentLanguage } from './documentLanguage'

/** The language the person chose, else the browser's first one the interface has, else English. */
function initialLanguage(): string {
  try {
    const chosen = localStorage.getItem('fabrique-lang')
    if (chosen) return chosen
  } catch {
    // Storage refused (a private window, blocked site data): the browser's language.
  }
  return browserLanguage()
}

i18n
  .use(initReactI18next)
  .init({
    resources: {
      en: { translation: en },
      es: { translation: es },
    },
    lng: initialLanguage(),
    fallbackLng: 'en',
    interpolation: { escapeValue: false },
  })

syncDocumentLanguage(i18n)

export default i18n

import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import en from './en.json'
import es from './es.json'
import { syncDocumentLanguage } from './documentLanguage'

function savedLanguage(): string {
  try {
    return localStorage.getItem('fabrique-lang') || 'en'
  } catch {
    // Storage refused (a private window, blocked site data): English.
    return 'en'
  }
}

i18n
  .use(initReactI18next)
  .init({
    resources: {
      en: { translation: en },
      es: { translation: es },
    },
    lng: savedLanguage(),
    fallbackLng: 'en',
    interpolation: { escapeValue: false },
  })

syncDocumentLanguage(i18n)

export default i18n

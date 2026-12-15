import { createInstance } from 'i18next'
import { afterEach, describe, expect, it } from 'vitest'
import { interfaceLanguage, syncDocumentLanguage } from './documentLanguage'

describe('the page language (WCAG 2.2 SC 3.1.1)', () => {
  afterEach(() => { document.documentElement.lang = 'en' })

  it('reads a language as the interface shows it', () => {
    expect(interfaceLanguage('es')).toBe('es')
    expect(interfaceLanguage('es-AR')).toBe('es')
    expect(interfaceLanguage('EN-gb')).toBe('en')
    expect(interfaceLanguage('fr')).toBe('en')
    expect(interfaceLanguage(undefined)).toBe('en')
  })

  it('puts the chosen language on <html lang> at once and on every change', async () => {
    const instance = createInstance()
    await instance.init({ lng: 'es', fallbackLng: 'en', resources: { en: { translation: {} }, es: { translation: {} } } })
    const stop = syncDocumentLanguage(instance)
    expect(document.documentElement.lang).toBe('es')

    await instance.changeLanguage('en')
    expect(document.documentElement.lang).toBe('en')
    await instance.changeLanguage('es-MX')
    expect(document.documentElement.lang).toBe('es')

    stop()
    await instance.changeLanguage('en')
    expect(document.documentElement.lang).toBe('es')
  })
})

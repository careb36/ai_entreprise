import { afterEach, describe, expect, it, vi } from 'vitest'
import { browserLanguage } from './documentLanguage'

/** The interface's language after a fresh load of the page. */
async function loaded(): Promise<string> {
  vi.resetModules()
  return (await import('./index')).default.language
}

describe('the language of a first visit (issue #965)', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    localStorage.clear()
  })

  it("is the first of the browser's languages the interface has", () => {
    expect(browserLanguage(['es-AR', 'en'])).toBe('es')
    expect(browserLanguage(['fr-FR', 'es', 'en'])).toBe('es')
    expect(browserLanguage(['en-GB', 'es'])).toBe('en')
    expect(browserLanguage(['fr', 'de'])).toBe('en')
    expect(browserLanguage([])).toBe('en')
  })

  it("follows the browser, and a stored choice before it", async () => {
    vi.spyOn(navigator, 'languages', 'get').mockReturnValue(['es-MX', 'en'])
    expect(await loaded()).toBe('es')
    localStorage.setItem('fabrique-lang', 'en')
    expect(await loaded()).toBe('en')
  })

  it('follows the browser when storage is refused', async () => {
    vi.spyOn(navigator, 'languages', 'get').mockReturnValue(['es'])
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('refused') })
    expect(await loaded()).toBe('es')
  })
})

import { describe, expect, it } from 'vitest'
import en from './en.json'
import es from './es.json'

function leafKeys(resource: Record<string, unknown>, prefix = ''): string[] {
  return Object.entries(resource).flatMap(([key, value]) => {
    const path = prefix ? `${prefix}.${key}` : key
    return typeof value === 'object' && value !== null
      ? leafKeys(value as Record<string, unknown>, path)
      : [path]
  }).sort()
}

function leafValues(resource: Record<string, unknown>, prefix = ''): [string, string][] {
  return Object.entries(resource).flatMap(([key, value]) => {
    const path = prefix ? `${prefix}.${key}` : key
    return typeof value === 'object' && value !== null
      ? leafValues(value as Record<string, unknown>, path)
      : [[path, String(value)] as [string, string]]
  })
}

/** Whole words: `\b` does not see an accented letter as part of one. */
const word = (words: string) => new RegExp(`(?<!\\p{L})(?:${words})(?!\\p{L})`, 'iu')

const OFF_VOICE = word([
  // Voseo: the forms the files once had, and the commonest ones.
  'vos|sos|tenés|podés|querés|necesitás|sabés|hacés|debés|abrí|agregá|apretá|aprobá|buscá|cambiá|compilá|conectá|copiá|corregí|corré|creá|dejá',
  'descartá|desmarcá|detené|devolvé|elegí|encendé|escribí|esperá|guardá|hacé|iniciá|leé|mandá|marcá|mirá|pedí|poné|probá|publicá|reanudá|recargá',
  'revisá|seleccioná|soltá|terminá|usá|validá|volvé|pedile|escribila|dejalo|mandala',
  'usted|ustedes',
  // empresa, ejecución, retrabajo, computadora, aquí, costo.
  'compañías?|corridas?|rework|ordenador(?:es)?|acá|costes?',
].join('|'))

describe('translation resources', () => {
  it('keeps English and Spanish leaf key sets identical', () => {
    expect(leafKeys(es)).toEqual(leafKeys(en))
  })

  // One voice (docs/contexts/frontend.md, The i18n rule): "tú", and one word
  // per idea. Placeholders are names, not text.
  it('speaks Spanish with one voice: no voseo, no usted, no second word for the same thing', () => {
    const off = leafValues(es).filter(([, text]) => OFF_VOICE.test(text.replace(/\{\{.*?\}\}/g, '')))
    expect(off).toEqual([])
  })
})

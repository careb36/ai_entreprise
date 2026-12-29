import { act, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import i18n from '../i18n'
import type { Finding } from '../services/specifications'
import { FindingList } from './Findings'

const FINDINGS: Finding[] = [
  {
    severity: 'blocking', where: 'REQ-1.1', code: 'empty_step', message: 'The criterion leaves given, when empty.',
    message_key: 'serverText.specification.empty_step',
    message_params: { steps: [
      { text: 'given', message_key: 'serverText.specification.step_given', message_params: {} },
      { text: 'when', message_key: 'serverText.specification.step_when', message_params: {} },
    ] },
  },
  {
    severity: 'blocking', where: 'Q1', code: 'open_question', message: 'Unanswered: Who signs in?',
    message_key: 'serverText.specification.open_question', message_params: {}, message_quote: 'Who signs in?',
  },
  {
    severity: 'blocking', where: 'MOD-1', code: 'unknown_module', message: 'It depends on "Ghost & Co", which is no module here.',
    message_key: 'serverText.architecture.depends_on_unknown', message_params: { module: 'Ghost & Co' },
  },
  { severity: 'blocking', where: 'X-1', code: 'later', message: 'A newer server says this.', message_key: 'serverText.specification.from_a_newer_server' },
  {
    severity: 'warning', where: 'spec', code: 'quality_area_missing', message: 'No quality attribute says what is expected of security.',
    message_key: 'serverText.specification.quality_area_missing',
    message_params: { area: { text: 'security', message_key: 'serverText.specification.area_security', message_params: {} } },
  },
]

const texts = (name: string) => [...screen.getByRole('list', { name }).querySelectorAll('li')].map(item => item.textContent)

describe('FindingList', () => {
  afterEach(async () => { await act(async () => { await i18n.changeLanguage('en') }) })

  it('words each finding in the interface language and shows what a person wrote as written', async () => {
    await i18n.changeLanguage('es')
    render(<><FindingList findings={FINDINGS} severity="blocking" /><FindingList findings={FINDINGS} severity="warning" /></>)
    expect(texts('Bloqueantes')).toEqual([
      'REQ-1.1El criterio tiene pasos vacíos: dado; cuando.',
      'Q1Sin responder: Who signs in?',
      'MOD-1Depende de «Ghost & Co», que no es un módulo de esta arquitectura.',
      'X-1A newer server says this.',
    ])
    expect(texts('Advertencias')).toEqual(['specNingún atributo de calidad dice qué se espera en cuanto a seguridad.'])
  })

  it('changes its words with the language', async () => {
    render(<FindingList findings={FINDINGS} severity="warning" />)
    expect(texts('Warnings')).toEqual(['specNo quality attribute says what is expected of security.'])
    await act(async () => { await i18n.changeLanguage('es') })
    expect(texts('Advertencias')[0]).toContain('seguridad')
  })
})

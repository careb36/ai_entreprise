import { afterEach, describe, expect, it } from 'vitest'
import i18n from '../i18n'
import { serverText, serverTextLine } from './serverText'

const STORED = 'Pre-review quality gate failed after 2 rework(s) — blocked for manual triage: Too short (99 words, minimum 180)'
const BLOCKED = {
  message_key: 'serverText.gate.text_blocked',
  message_params: {
    count: 2,
    reason: {
      text: 'Too short (99 words, minimum 180)',
      message_key: 'serverText.reason.too_short',
      message_params: { count: 99, minimum: 180 },
    },
  },
}

describe('a text the backend stored', () => {
  afterEach(async () => { await i18n.changeLanguage('en') })

  it("says the platform's own text in the interface language, nested reasons included", async () => {
    expect(serverText(BLOCKED, STORED).text).toBe(
      'Blocked for a person after 2 reworks: the deliverable is too short (99 words, minimum 180).')
    await i18n.changeLanguage('es')
    expect(serverText(BLOCKED, STORED).text).toBe(
      'Bloqueada hasta que actúe una persona, después de 2 retrabajos: el entregable es demasiado corto (99 palabras, mínimo 180).')
    const once = { ...BLOCKED, message_params: { ...BLOCKED.message_params, count: 1 } }
    expect(serverText(once, STORED).text).toContain('después de 1 retrabajo:')
  })

  it('keeps what it quotes as written, apart from the words', async () => {
    await i18n.changeLanguage('es')
    const refuted = {
      message_key: 'serverText.gate.delivery_blocked',
      message_params: { count: 3, problem: { text: 'tests failed', message_key: 'serverText.problem.tests_failed', message_params: {} } },
      message_quote: 'FAILED tests/test_a.py::test_b - assert 1 == 2',
    }
    expect(serverText(refuted, 'x')).toEqual({
      text: 'Bloqueada hasta que actúe una persona, después de 3 retrabajos: fallaron las pruebas.',
      quote: 'FAILED tests/test_a.py::test_b - assert 1 == 2',
    })
    expect(serverTextLine(refuted, 'x')).toMatch(/fallaron las pruebas: FAILED tests/)
  })

  it('lists several reasons, a claim among them as it was said', async () => {
    await i18n.changeLanguage('es')
    const held = {
      message_key: 'serverText.hold.high_risk',
      message_params: {
        reasons: [
          { text: 'authentication: src/auth.py', message_key: 'serverText.risk.authentication', message_params: {}, message_quote: 'src/auth.py' },
          'raised for {{count}} reasons $t(nav.home)',
        ],
      },
    }
    // A quoted text is never read as a template.
    expect(serverText(held, 'x').text).toContain('toca la autenticación: src/auth.py; raised for {{count}} reasons $t(nav.home).')
  })

  it('puts a delivery and its notes one sentence after another', () => {
    const delivery = {
      message_key: 'serverText.delivery.refuted',
      message_params: {
        notes: [
          { message_key: 'serverText.delivery.run', message_params: { run: 7, verdict: { text: 'refuted', message_key: 'serverText.verdict.refuted', message_params: {} } } },
          { message_key: 'serverText.delivery.without_git_undo', message_params: {}, message_quote: 'not a repository' },
        ],
      },
    }
    expect(serverText(delivery, 'x').text).toBe('The delivery was refuted. Evidence run #7: refuted. '
      + 'Delivered with no task branch: the files are in the folder, with a snapshot to undo them: not a repository')
    expect(serverText({ ...delivery, message_params: { notes: [] } }, 'x').text).toBe('The delivery was refuted.')
  })

  it('words an observation a gate quotes, and keeps what that one quotes', async () => {
    await i18n.changeLanguage('es')
    const blocked = {
      message_key: 'serverText.gate.delivery_blocked',
      message_params: { count: 1, problem: { text: 'tests failed', message_key: 'serverText.problem.tests_failed', message_params: {} } },
      message_quote: '`pytest -q` exited 1: assert 1 == 2',
      message_quote_code: {
        message_key: 'serverText.observed.tests_failed', message_quote: 'assert 1 == 2',
        message_params: {
          command: '`pytest -q`', exit: 1,
          cut: { text: ' [output truncated]', message_key: 'serverText.observed.output_cut_unknown', message_params: {} },
        },
      },
    }
    expect(serverText(blocked, 'x')).toEqual({
      text: 'Bloqueada hasta que actúe una persona, después de 1 retrabajo: fallaron las pruebas. '
        + 'Pruebas: `pytest -q` terminó con código 1. La salida se recortó.',
      quote: 'assert 1 == 2',
    })
    const unknown = { ...blocked, message_quote_code: { message_key: 'serverText.observed.not_yet' } }
    expect(serverText(unknown, 'x').quote).toBe(blocked.message_quote)
  })

  it('says only the counts a run stated, and nothing where there is nothing to add', async () => {
    await i18n.changeLanguage('es')
    const count = (name: string, n: number) => ({ text: 'x', message_key: `serverText.observed.count_${name}`, message_params: { count: n } })
    const passed = (...counts: unknown[]) => serverText({
      message_key: 'serverText.observed.tests_passed', message_params: { command: '`pytest`', counts, cut: '' },
    }, 'x').text
    expect(passed(count('passed', 5))).toBe('Pruebas: `pytest` terminó con código 0 (5 pasaron).')
    expect(passed(count('passed', 1), count('skipped', 2))).toBe('Pruebas: `pytest` terminó con código 0 (1 pasó; 2 omitidas).')
    expect(serverText({ message_key: 'serverText.observed.tools_used', message_params: { count: 1, tools: ['s.t'], notes: [] } }, 'x').text)
      .toBe('1 llamada a herramientas MCP: s.t.')
  })

  it("says a sprint's retrospective a line at a time, an agent's words as they were", async () => {
    await i18n.changeLanguage('es')
    const note = {
      text: 'x', message_key: 'serverText.retro.note', message_quote: 'the store is async',
      message_params: { id: 7, role: 'Developer', kind: { text: 'gotcha', message_key: 'serverText.note.gotcha', message_params: {} } },
    }
    const blocked = {
      text: 'x', message_key: 'serverText.retro.blocked_task',
      message_params: { title: 'Login', reason: { text: 'NEEDS WORK: no tests' } },
    }
    const summary = {
      message_key: 'serverText.retro.summary',
      message_params: {
        sprint: 4,
        lines: [
          { text: 'x', message_key: 'serverText.retro.completed', message_params: { done: 1, total: 2, percent: 50 } },
          blocked,
          '  • an older one, with no code',
          note,
        ],
      },
    }
    expect(serverText(summary, 'x').text).toBe([
      'Retrospectiva del sprint 4:',
      '- Tareas terminadas: 1 de 2 (50 %)',
      '  • Login: NEEDS WORK: no tests',
      '  • an older one, with no code',
      '  • #7, trampa (Developer): the store is async',
    ].join('\n'))
  })

  it.each([
    ["no code (an older record, an agent's text)", {}],
    ['a code this build does not know', { message_key: 'serverText.gate.not_yet', message_params: {} }],
    ['a key outside its own words', { message_key: 'home.attention.title' }],
  ])('shows the stored sentence for %s', async (_, message) => {
    await i18n.changeLanguage('es')
    expect(serverText(message, STORED)).toEqual({ text: STORED })
  })
})

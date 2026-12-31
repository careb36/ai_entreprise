/** Two people with one form open (issue #1045), on a wiki page, a person's section and the document template: a server that keeps one text and its tag. */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { act, type ReactElement } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Wiki from './Wiki'
import { PersonSections } from '../components/documentation/PersonSections'
import { TemplatePanel } from '../components/documentation/TemplatePanel'
import { queryClient } from '../lib/queryClient'
import { personSections, statement } from '../test/documentationFixtures'
import { useAppStore } from '../store/useAppStore'
import { useAuthStore } from '../store/useAuthStore'

const response = (status: number, body: unknown) => ({ ok: status < 300, status, json: async () => body } as Response)
const LEO = 'leo@acme.test'

/** *read* answers a GET of the text now; a write from another text than its own is refused, as is any read while `down`. */
function serve<T>(first: T, read: (path: string, now: T, tag: string) => unknown, apply: (now: T, sent: Record<string, unknown>) => T) {
  const server = { now: first, texts: 1, writes: [] as Record<string, unknown>[], down: false, someoneSaves: (text: T) => { server.now = text; server.texts += 1 } }
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit = {}) => {
    const { pathname, searchParams } = new URL(url)
    const tag = `t${server.texts}`
    if ((init.method ?? 'GET') === 'GET') return server.down ? response(400, { detail: 'down' }) : response(200, read(pathname, server.now, tag))
    const { made_from: madeFrom = searchParams.get('made_from'), ...sent } = JSON.parse(String(init.body ?? '{}'))
    if (madeFrom === 'none' && tag !== 'none') return response(409, { detail: { code: 'wiki_page_exists', slug: 'store', message: 'taken' } })
    if (madeFrom !== tag) return response(409, { detail: { code: 'edited_meanwhile', by: LEO, message: 'changed' } })
    server.writes.push(sent)
    server.someoneSaves(apply(server.now, sent))
    return response(200, read(pathname, server.now, `t${server.texts}`))
  }))
  return server
}

const show = (ui: ReactElement) => render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)
const write = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))

beforeEach(() => {
  queryClient.clear()
  useAppStore.setState({ companyId: 4 })
  useAuthStore.setState({ expiresAt: Date.now() + 60_000, memberships: [{ company_id: 4, human_role: 'Owner' }] })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  useAuthStore.getState().logout()
  queryClient.clear()
})

describe('a wiki page someone else saved meanwhile', () => {
  interface Text { title: string; body: string; version: number }
  const PROPOSAL = {
    id: 9, page_id: 1, number: 3, author_kind: 'agent', author: 'TechWriter', sprint_id: 4, title: 'Store', body: 'New.', sources: [], findings: [],
    status: 'proposed', decided_by: null, decided_at: null, decision_reason: null, created_at: null, blocks: [],
  }
  const page = ({ title, body, version }: Text, tag: string) => ({
    id: 1, slug: 'store', kind: 'concept', title, body, version, status: 'current', person_locked: true, proposed_version_id: 9, module: null, edit_tag: tag,
    lint_reasons: [], linted_at: null, updated_at: null, language: 'en', sources: [], links: [], lint: [], current_version: null, proposed_version: PROPOSAL,
    blocks: [{ kind: 'paragraph', line: 1, text: body, sources: [], statement: false }],
  })
  const wiki = () => serve<Text>({ title: 'Store', body: 'Saves rows.', version: 1 },
    (path, now, tag) => (path.endsWith('/wiki') ? { pages: [page(now, tag)], kinds: [], language: 'en', settings: { write_to_repo: false } } : page(now, tag)),
    (now, sent) => ({ ...now, ...sent, version: now.version + 1 }))

  async function edit() {
    const server = wiki()
    show(<Wiki />)
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    write('Body (Markdown)', 'Mine.')
    return server
  }

  it('keeps my text, takes their title, and saves both the second time', async () => {
    const server = await edit()
    server.someoneSaves({ title: 'The store', body: 'Saves rows.', version: 2 })
    press('Save')
    const notice = await screen.findByRole('alert')
    expect(notice).toHaveTextContent(`${LEO} saved changes here while you were editing`)
    expect(notice).toHaveTextContent('now in your form: Title')
    expect(server.writes).toEqual([])
    expect(screen.getByLabelText('Body (Markdown)')).toHaveValue('Mine.')
    press('Save')
    await waitFor(() => expect(server.writes).toEqual([{ kind: 'concept', title: 'The store', body: 'Mine.' }]))
    await waitFor(() => expect(screen.queryByLabelText('Body (Markdown)')).not.toBeInTheDocument())
  })

  it('keeps the form and what is in it when a new version arrives or a read fails', async () => {
    const server = await edit()
    server.someoneSaves({ title: 'The store', body: 'Theirs.', version: 2 })
    await act(async () => { await queryClient.refetchQueries() })
    expect(await screen.findByRole('heading', { name: 'The store' })).toBeInTheDocument()
    expect(screen.getByLabelText('Body (Markdown)')).toHaveValue('Mine.')
    server.down = true
    await act(async () => { await queryClient.refetchQueries() })
    expect(screen.getByLabelText('Body (Markdown)')).toHaveValue('Mine.')
    press('Save')
    expect(await screen.findByRole('alert')).toHaveTextContent(`${LEO} changed this since you opened it`)
    expect(screen.getByLabelText('Body (Markdown)')).toHaveValue('Mine.')
  })

  it('does not accept a proposal over a page I have not seen, and shows it', async () => {
    const server = wiki()
    show(<Wiki />)
    await screen.findByRole('button', { name: /Accept/ })
    server.someoneSaves({ title: 'Store', body: 'Theirs.', version: 2 })
    press(/Accept/)
    expect(await screen.findByRole('alert')).toHaveTextContent(`${LEO} changed this since you opened it`)
    expect(await screen.findByText('Theirs.')).toBeInTheDocument()
    expect(server.writes).toEqual([])
    press(/Accept/)
    await waitFor(() => expect(server.writes).toHaveLength(1))
  })

  it('does not empty a page by creating one with its identifier', async () => {
    const server = wiki()
    show(<Wiki />)
    fireEvent.click(await screen.findByRole('button', { name: 'New page' }))
    write(/Slug/, 'store')
    write(/Title/, 'Another')
    press('Create')
    expect(await screen.findByRole('alert')).toHaveTextContent('There is already a page with the identifier “store”')
    expect(server.writes).toEqual([])
  })
})

describe("a person's section someone else wrote meanwhile", () => {
  const sections = (text: string) => serve<string>(text,
    (_, now, tag) => {
      const list = personSections(now ? statement({ text: now }) : null)
      return { ...list, sections: list.sections.map(s => (s.key === 'charter.budget' ? { ...s, edit_tag: tag } : s)) }
    }, (_, sent) => String(sent.text ?? ''))

  it('keeps mine, shows theirs and can use it', async () => {
    const server = sections('Forty thousand.')
    show(<PersonSections companyId={4} document="charter" canWrite />)
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    write(/Budget envelope/, 'Mine.')
    server.someoneSaves('Fifty thousand.')
    press('Save')
    const notice = await screen.findByRole('alert')
    expect(notice).toHaveTextContent('You both changed: Budget envelope')
    expect(notice).toHaveTextContent('Fifty thousand.')
    expect(screen.getByLabelText(/Budget envelope/)).toHaveValue('Mine.')
    press('Discard mine and use theirs')
    expect(screen.getByLabelText(/Budget envelope/)).toHaveValue('Fifty thousand.')
    expect(server.writes).toEqual([])
  })

  it('does not withdraw a statement I have not read', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const server = sections('Forty thousand.')
    show(<PersonSections companyId={4} document="charter" canWrite />)
    await screen.findByRole('button', { name: 'Withdraw' })
    server.someoneSaves('Fifty thousand.')
    press('Withdraw')
    expect(await screen.findByRole('alert')).toHaveTextContent(`${LEO} changed this since you opened it`)
    expect(await screen.findByText('Fifty thousand.')).toBeInTheDocument()
    expect(server.writes).toEqual([])
  })
})

describe('a document template another Owner saved meanwhile', () => {
  const DEFAULTS = {
    organisation: 'Acme', reference_scheme: '', page_size: 'A4', margins_mm: { top: 18, right: 16, bottom: 18, left: 16 },
    font_family: 'DejaVu Sans', font_size_pt: 9.5, heading_colour: '#1B1B1B', table_header_colour: '#ECECEC', header: '', footer: '', document_order: [], logo: '',
  }
  const SCHEMA = {
    version: 1, fields: [], defaults: DEFAULTS, page_sizes: ['A4'], fonts: ['DejaVu Sans'], header_placeholders: [], reference_placeholders: [], min_contrast: 4.5,
    logo: { formats: ['PNG'], max_upload_bytes: 10, max_source_side: 1, box_mm: [1, 1], available: true },
  }

  it('merges field by field, each margin its own, and goes on from what it saved', async () => {
    const server = serve<typeof DEFAULTS>(DEFAULTS, (_, now, tag) => ({
      current: { version: 1, template: now, sha256: 'ab'.repeat(32), set_by: LEO, set_at: null, project: '' }, edit_tag: tag, history: [], schema: SCHEMA,
    }), (now, sent) => ({ ...now, ...(sent.template as typeof DEFAULTS) }))
    show(<TemplatePanel companyId={3} isOwner documentKeys={[]} />)
    fireEvent.click(await screen.findByRole('button', { name: /Export template/ }))
    await screen.findByLabelText('Top margin (mm)')
    write('Top margin (mm)', '20')
    server.someoneSaves({ ...DEFAULTS, footer: 'Theirs', margins_mm: { ...DEFAULTS.margins_mm, top: 30, left: 25 } })
    press('Save as a new version')
    const notice = await screen.findByRole('alert')
    expect(notice).toHaveTextContent('You both changed: Top margin (mm)')
    expect(notice).toHaveTextContent('30')
    expect(screen.getByLabelText('Left margin (mm)')).toHaveValue(25)
    expect(server.writes).toEqual([])
    press('Save as a new version')
    await waitFor(() => expect(server.writes).toHaveLength(1))
    expect(server.writes[0].template).toMatchObject({ footer: 'Theirs', margins_mm: { top: 20, right: 16, bottom: 18, left: 25 } })
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
    write('Page footer', 'Again')
    press('Save as a new version')
    await waitFor(() => expect(server.writes).toHaveLength(2))
  })
})

/** Two people with one draft's form open (issue #1038): the page against a server that keeps one text and its tag. */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ArchitectureDetail from './ArchitectureDetail'
import SpecificationDetail from './SpecificationDetail'
import { DRAFT_ARCHITECTURE } from '../test/architectureFixtures'
import { APPROVED, DRAFT } from '../test/specificationFixtures'
import { queryClient } from '../lib/queryClient'
import { useAppStore } from '../store/useAppStore'
import { useAuthStore } from '../store/useAuthStore'

const response = (status: number, body: unknown) => ({ ok: status < 300, status, json: async () => body } as Response)

/** A server with one document: a save made from another text than its own is refused. */
function serve<T extends { id: number }>(kind: string, document: T) {
  let now: T & { edit_tag: string; read_tag: string; drafted_by: string } = { ...document, edit_tag: 't1', read_tag: 't1', drafted_by: 'ana@acme.test' }
  const approvals: unknown[] = []
  const saves: Record<string, unknown>[] = []
  let texts = 1
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit = {}) => {
    const { pathname } = new URL(url)
    if (pathname === `/v1/specifications/${APPROVED.id}`) return response(200, APPROVED)
    if (pathname === `/v1/${kind}/${document.id}/approve`) {
      const { read } = JSON.parse(String(init.body))
      if (read !== now.read_tag) return response(409, { detail: { code: 'draft_changed_since_read', message: 'changed' } })
      approvals.push(read)
      now = { ...now, status: 'approved' }
      return response(200, now)
    }
    if (pathname !== `/v1/${kind}/${document.id}`) return response(200, { architectures: [], specifications: [], versions: [] })
    if (init.method !== 'PUT') return response(200, now)
    const { made_from: madeFrom, ...body } = JSON.parse(String(init.body))
    if (madeFrom !== now.edit_tag) {
      return response(409, { detail: { code: 'draft_edited_meanwhile', by: now.drafted_by, message: 'changed' } })
    }
    saves.push(body)
    now = { ...now, title: body.title, edit_tag: `t${++texts}`, read_tag: `t${texts}` }
    return response(200, now)
  }))
  return { saves, approvals, someoneSaves: (changes: Partial<T>) => { now = { ...now, ...changes, edit_tag: `t${++texts}`, read_tag: `t${texts}`, drafted_by: 'leo@acme.test' } } }
}

function open(path: string) {
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/company/specifications/:id" element={<SpecificationDetail />} />
          <Route path="/company/specifications/:specId/architectures/:id" element={<ArchitectureDetail />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const write = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const save = () => fireEvent.click(screen.getByRole('button', { name: 'Save' }))

describe('a draft someone else saved while its form was open', () => {
  beforeEach(() => {
    queryClient.clear()
    useAppStore.setState({ companyId: 4 })
    useAuthStore.setState({ expiresAt: Date.now() + 60_000, memberships: [{ company_id: 4, human_role: 'Manager' }] })
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    useAuthStore.getState().logout()
    queryClient.clear()
  })

  async function editSpecification() {
    const server = serve('specifications', DRAFT)
    open(`/company/specifications/${DRAFT.id}`)
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    write('Summary', 'My summary')
    return server
  }

  it('keeps what I wrote, brings in their other changes, and saves both the second time', async () => {
    const { saves, someoneSaves } = await editSpecification()
    someoneSaves({ constraints: ['Postgres only', 'No cloud'] })
    save()
    const notice = await screen.findByRole('alert')
    expect(notice).toHaveTextContent('leo@acme.test saved changes here while you were editing')
    expect(notice).toHaveTextContent('now in your form: Constraints')
    expect(notice).toHaveFocus()
    expect(saves).toEqual([])
    expect(screen.getByLabelText('Summary')).toHaveValue('My summary')
    expect(screen.getByLabelText('Constraint 2')).toHaveValue('No cloud')
    save()
    await waitFor(() => expect(saves).toHaveLength(1))
    expect(saves[0]).toMatchObject({ summary: 'My summary', constraints: ['Postgres only', 'No cloud'] })
    await waitFor(() => expect(screen.queryByRole('form')).not.toBeInTheDocument())
  })

  it('shows their text of a part we both changed, and can use it instead of mine', async () => {
    const { saves, someoneSaves } = await editSpecification()
    someoneSaves({ summary: 'Their summary' })
    save()
    const notice = await screen.findByRole('alert')
    expect(notice).toHaveTextContent('You both changed: Summary')
    expect(notice).toHaveTextContent('Their summary')
    expect(screen.getByLabelText('Summary')).toHaveValue('My summary')
    fireEvent.click(screen.getByRole('button', { name: 'Discard mine and use theirs' }))
    expect(screen.getByLabelText('Summary')).toHaveValue('Their summary')
    expect(saves).toEqual([])
  })

  it('does the same for someone saving again before the second try', async () => {
    const { saves, someoneSaves } = await editSpecification()
    someoneSaves({ title: 'Second' })
    save()
    await screen.findByRole('alert')
    someoneSaves({ title: 'Third' })
    save()
    await waitFor(() => expect(screen.getAllByLabelText('Title')[0]).toHaveValue('Third'))
    expect(screen.getByLabelText('Summary')).toHaveValue('My summary')
    expect(saves).toEqual([])
  })

  it('still says why a later save failed for another reason', async () => {
    const { someoneSaves } = await editSpecification()
    someoneSaves({ title: 'Second' })
    save()
    await screen.findByRole('alert')
    expect(screen.queryByText('changed')).not.toBeInTheDocument()
    vi.mocked(fetch).mockImplementationOnce(async () => response(422, { detail: 'The disk is full' }))
    save()
    expect(await screen.findByText('The disk is full')).toBeInTheDocument()
    expect(screen.getByLabelText('Summary')).toHaveValue('My summary')
  })

  it('keeps the form and what I wrote when it cannot read theirs', async () => {
    const { saves, someoneSaves } = await editSpecification()
    someoneSaves({ summary: 'Their summary' })
    const answer = vi.mocked(fetch).getMockImplementation()!
    vi.mocked(fetch).mockImplementation(async (url, init) => init?.method === 'PUT' ? answer(url, init) : response(403, { detail: 'No' }))
    save()
    expect(await screen.findByText(/leo@acme.test changed this draft since you opened it/)).toBeInTheDocument()
    expect(screen.getByLabelText('Summary')).toHaveValue('My summary')
    vi.mocked(fetch).mockImplementation(answer)
    save()
    expect(await screen.findByText(/You both changed: Summary/)).toBeInTheDocument()
    expect(saves).toEqual([])
  })

  it('holds for an architecture', async () => {
    const { saves, someoneSaves } = serve('architectures', DRAFT_ARCHITECTURE)
    open(`/company/specifications/${APPROVED.id}/architectures/${DRAFT_ARCHITECTURE.id}`)
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    write('Overview', 'My overview')
    someoneSaves({ title: 'Their title' })
    save()
    expect(await screen.findByText(/leo@acme.test saved changes here/)).toBeInTheDocument()
    expect(screen.getAllByLabelText('Title')[0]).toHaveValue('Their title')
    save()
    await waitFor(() => expect(saves).toHaveLength(1))
    expect(saves[0]).toMatchObject({ title: 'Their title', overview: 'My overview' })
  })
})

describe('an approval of a draft that changed after the person read it', () => {
  const READY = { ok: true, blocking: 0, warnings: 0, findings: [] }
  beforeEach(() => {
    queryClient.clear()
    useAppStore.setState({ companyId: 4 })
    useAuthStore.setState({ expiresAt: Date.now() + 60_000, memberships: [{ company_id: 4, human_role: 'Manager' }] })
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    useAuthStore.getState().logout()
    queryClient.clear()
  })
  const approve = () => fireEvent.click(screen.getByRole('button', { name: 'Approve' }))

  it('approves nothing, shows what changed, and approves the text now on the page', async () => {
    const { approvals, someoneSaves } = serve('specifications', { ...DRAFT, check: READY, questions: [{ question: 'Which currencies?', answer: 'USD' }] })
    open(`/company/specifications/${DRAFT.id}`)
    await screen.findByRole('button', { name: 'Approve' })
    someoneSaves({ summary: 'Sell things.', questions: [{ question: 'Which currencies?', answer: 'EUR' }] })
    approve()
    const notice = await screen.findByRole('alert')
    expect(notice).toHaveTextContent('so it was not approved')
    expect(notice).toHaveFocus()
    expect(within(notice).getByRole('region', { name: 'Summary' })).toHaveTextContent('No longer thereBuy things.Now it saysSell things.')
    expect(within(notice).getByRole('region', { name: 'Open questions' })).toHaveTextContent('USDNow it saysEUR')
    expect(within(notice).queryByRole('region', { name: 'Requirements' })).not.toBeInTheDocument()
    expect(screen.queryByText(/Could not approve/)).not.toBeInTheDocument()
    expect(approvals).toEqual([])
    approve()
    await waitFor(() => expect(approvals).toEqual(['t2']))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument())
  })

  it('says why when it cannot read the draft again', async () => {
    const { someoneSaves } = serve('specifications', { ...DRAFT, check: READY })
    open(`/company/specifications/${DRAFT.id}`)
    await screen.findByRole('button', { name: 'Approve' })
    someoneSaves({ summary: 'Sell things.' })
    const answer = vi.mocked(fetch).getMockImplementation()!
    vi.mocked(fetch).mockImplementation(async (url, init) => init?.method === 'POST' ? answer(url, init) : response(403, { detail: 'No' }))
    approve()
    expect(await screen.findByText(/Could not approve it/)).toHaveTextContent('changed after you read it')
  })

  it('holds for an architecture', async () => {
    const { approvals, someoneSaves } = serve('architectures', { ...DRAFT_ARCHITECTURE, check: READY })
    open(`/company/specifications/${APPROVED.id}/architectures/${DRAFT_ARCHITECTURE.id}`)
    await screen.findByRole('button', { name: 'Approve' })
    someoneSaves({ overview: 'Another overview' })
    approve()
    expect(within(await screen.findByRole('alert')).getByRole('region', { name: 'Overview' })).toHaveTextContent('Another overview')
    expect(approvals).toEqual([])
    approve()
    await waitFor(() => expect(approvals).toEqual(['t2']))
  })
})

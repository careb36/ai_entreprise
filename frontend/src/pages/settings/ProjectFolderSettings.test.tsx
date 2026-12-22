// Settings > Project folder: view, check and change it (issue #966).
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ProjectFolderSettings } from './ProjectFolderSettings'
import { queryClient } from '../../lib/queryClient'
import type { ProjectFolderState } from '../../services/projectFolder'
import { useAppStore } from '../../store/useAppStore'
import { useAuthStore } from '../../store/useAuthStore'
import { inspection, MAC_HOST } from '../../test/companyNewFixtures'

const recorded = (path: string | null, over: Partial<ProjectFolderState> = {}): ProjectFolderState => ({
  company_id: 4, path, running: [], open_work: [],
  check: path ? { state: 'observed', reason: null, project: inspection(path) } : null, ...over,
})

function show(state: ProjectFolderState, role: 'Manager' | 'Viewer' = 'Manager', put?: () => { status: number; body: unknown }) {
  let current = state
  useAuthStore.setState({ expiresAt: Date.now() + 60_000, memberships: [{ company_id: 4, human_role: role }] })
  const fetch = vi.fn(async (url: string, init: RequestInit = {}) => {
    const { pathname, searchParams } = new URL(url)
    const reply = (status: number, body: unknown) => ({ ok: status < 300, status, json: async () => body }) as Response
    if (pathname === '/v1/workspace/status') return reply(200, { connected: true, state: 'connected', host: MAC_HOST, jetstream: true })
    if (pathname === '/v1/workspace/inspect') return reply(200, inspection(String(searchParams.get('path'))))
    if (pathname === '/v1/companies/4/project_folder') {
      if (init.method !== 'PUT') return reply(200, current)
      const answer = put?.()
      if (answer) return reply(answer.status, answer.body)
      current = recorded(JSON.parse(String(init.body)).path)
      return reply(200, { ...current, changed: true, git_workflow: true })
    }
    return reply(404, {})
  })
  vi.stubGlobal('fetch', fetch)
  render(<QueryClientProvider client={queryClient}><MemoryRouter><ProjectFolderSettings /></MemoryRouter></QueryClientProvider>)
  return fetch
}
const puts = (fetch: ReturnType<typeof show>) =>
  fetch.mock.calls.filter(([, init]) => init?.method === 'PUT').map(([, init]) => JSON.parse(String(init?.body)))

async function choose(path: string) {
  const field = await screen.findByLabelText('Project folder')
  fireEvent.change(field, { target: { value: path } })
  fireEvent.blur(field)
}
const save = () => screen.getByRole('button', { name: 'Save folder' })

describe('ProjectFolderSettings', () => {
  beforeEach(() => { queryClient.clear(); useAppStore.setState({ companyId: 4 }) })
  afterEach(() => { vi.unstubAllGlobals(); useAuthStore.getState().logout(); queryClient.clear() })

  it('says that nothing runs without a folder, and saves one once it is checked', async () => {
    const fetch = show(recorded(null))
    expect(await screen.findByText(/Its sprints do not start until you set one/)).toBeInTheDocument()
    expect(save()).toBeDisabled()
    await choose('/Users/ana/shop')
    await waitFor(() => expect(save()).toBeEnabled())
    fireEvent.click(save())
    expect(await screen.findByText('Folder saved')).toBeInTheDocument()
    expect(puts(fetch)).toEqual([{ path: '/Users/ana/shop', leave_open_work: false }])
    expect(screen.getByTestId('project-card')).toHaveTextContent('/Users/ana/shop')
  })

  it('holds the change while a sprint runs and links to it', async () => {
    show(recorded('/Users/ana/old', { running: [{ id: 7, name: 'Checkout', tasks: 0 }] }))
    await choose('/Users/ana/shop')
    expect(await screen.findByRole('link', { name: 'Checkout' })).toHaveAttribute('href', '/sprints/7/board')
    await screen.findByText('/Users/ana/shop')
    expect(save()).toBeDisabled()
  })

  it('asks before leaving unfinished work in the old folder', async () => {
    const fetch = show(recorded('/Users/ana/old', { open_work: [{ id: 7, name: 'Checkout', tasks: 2 }] }))
    await choose('/Users/ana/shop')
    await screen.findByText('/Users/ana/shop')
    expect(save()).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Change the folder and leave that work behind' }))
    fireEvent.click(save())
    await waitFor(() => expect(puts(fetch)).toEqual([{ path: '/Users/ana/shop', leave_open_work: true }]))
  })

  it('shows the reason when the daemon refuses the recorded folder or the new one', async () => {
    show(recorded('/etc', { check: { state: 'refused', reason: 'outside the allowed folders', project: null } }), 'Manager',
      () => ({ status: 403, body: { detail: 'That folder is not allowed here' } }))
    expect(await screen.findByText(/refused this folder: outside the allowed folders/)).toBeInTheDocument()
    await choose('/Users/ana/shop')
    await waitFor(() => expect(save()).toBeEnabled())
    fireEvent.click(save())
    expect(await screen.findByText('That folder is not allowed here')).toBeInTheDocument()
  })

  it('shows a Viewer the folder and no form', async () => {
    show(recorded('/Users/ana/old'), 'Viewer')
    expect(await screen.findByText('/Users/ana/old')).toBeInTheDocument()
    expect(screen.queryByLabelText('Project folder')).not.toBeInTheDocument()
  })
})

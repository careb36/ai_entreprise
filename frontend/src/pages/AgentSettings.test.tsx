import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import AgentSettings from './AgentSettings'
import { useAppStore } from '../store/useAppStore'

type CatalogEntry = { id: string; provider: string; tier: string; description: string }

const catalogue = vi.hoisted(() => ({
  models: [] as CatalogEntry[],
  agents: [] as Record<string, unknown>[],
  role: null as string | null,
  connectionModels: [] as { value: string; label: string; connection: string }[],
}))

vi.mock('../components/ConnectionModelOptions', async importActual => ({
  ...(await importActual<typeof import('../components/ConnectionModelOptions')>()),
  useConnectionModelOptions: () => catalogue.connectionModels,
}))

vi.mock('../hooks/useQueries', () => {
  const mutation = () => ({ mutate: vi.fn(), isPending: false, isError: false })
  return {
    useAgents: () => ({ data: { agents: catalogue.agents }, isLoading: false, isError: false, refetch: vi.fn() }),
    useModels: () => ({ data: { models: catalogue.models, orchestrator: 'qwen3.6-flash' } }),
    useCreateAgent: mutation,
    useUpdateAgentConfig: mutation,
    useDeleteAgent: mutation,
    useGenerateAgentPrompt: mutation,
    useCurrentRole: () => catalogue.role,
  }
})

// The change history inside an open card has its own tests (agentSettings/ConfigHistory.test.tsx).
vi.mock('../hooks/useAgentConfigRevisions', () => ({
  useAgentConfigRevisions: () => ({ data: { revisions: [] }, isLoading: false, isError: false, refetch: vi.fn() }),
  useRollbackAgentConfig: () => ({ mutate: vi.fn(), isPending: false, isError: false, isSuccess: false }),
}))

function modelSelect(): HTMLSelectElement {
  const select = screen.getByRole('option', { name: 'qwen3.7-plus (qwen)' }).closest('select')
  if (!select) throw new Error('model select not rendered')
  return select
}

function optionLabels(select: HTMLSelectElement): string[] {
  return within(select).getAllByRole('option').map(option => option.textContent ?? '')
}

describe('AgentSettings model selector', () => {
  beforeEach(() => {
    catalogue.models = [
      { id: 'deepseek-v4-pro', provider: 'deepseek', tier: 'balanced', description: 'DeepSeek deepseek-v4-pro' },
      { id: 'qwen3.6-flash', provider: 'qwen', tier: 'balanced', description: 'Qwen qwen3.6-flash' },
      { id: 'qwen3.7-plus', provider: 'qwen', tier: 'balanced', description: 'Qwen qwen3.7-plus' },
    ]
    catalogue.agents = []
    catalogue.connectionModels = []
    useAppStore.setState({ companyId: 1, companyName: 'Routing Corp' })
  })

  afterEach(() => {
    useAppStore.setState({ companyId: null, companyName: null })
  })

  it('lists the models from /v1/models after a "Default for role" option, selected by default', () => {
    render(<AgentSettings />)
    fireEvent.click(screen.getByRole('button', { name: 'New agent' }))

    const select = modelSelect()
    expect(optionLabels(select)).toEqual([
      'Default for role',
      'deepseek-v4-pro (deepseek)',
      'qwen3.6-flash (qwen)',
      'qwen3.7-plus (qwen)',
    ])
    expect(select.value).toBe('')
    expect(screen.queryByText(/kimi-k2\.6/)).not.toBeInTheDocument()
  })

  it("offers the models the company's validated connections listed, and says which connection runs one", () => {
    catalogue.connectionModels = [
      { value: 'conn:7:deepseek-chat', label: 'Our DeepSeek · DeepSeek Chat', connection: 'Our DeepSeek' },
    ]
    render(<AgentSettings />)
    fireEvent.click(screen.getByRole('button', { name: 'New agent' }))

    const select = modelSelect()
    expect(optionLabels(select)).toContain('Our DeepSeek · DeepSeek Chat')
    expect(within(select).getByRole('group', { name: 'Company connection: Our DeepSeek' })).toBeInTheDocument()
    fireEvent.change(select, { target: { value: 'conn:7:deepseek-chat' } })
    expect(select.value).toBe('conn:7:deepseek-chat')
    expect(screen.queryByText(/not in catalog/)).not.toBeInTheDocument()
    expect(screen.getByText(/Runs through the company's connection Our DeepSeek/)).toBeInTheDocument()
  })

  it('lets a chosen model go back to "Default for role"', () => {
    render(<AgentSettings />)
    fireEvent.click(screen.getByRole('button', { name: 'New agent' }))

    const select = modelSelect()
    fireEvent.change(select, { target: { value: 'deepseek-v4-pro' } })
    expect(select.value).toBe('deepseek-v4-pro')

    fireEvent.change(select, { target: { value: '' } })
    expect(select.value).toBe('')
  })

  it('offers the new roles, named, with the Backend Developer as the new agent default', () => {
    render(<AgentSettings />)
    fireEvent.click(screen.getByRole('button', { name: 'New agent' }))

    const roleSelect = screen.getByRole('option', { name: 'UX/UI Designer' }).closest('select')
    if (!roleSelect) throw new Error('role select not rendered')
    const labels = optionLabels(roleSelect)
    for (const role of ['Developer', 'Backend Developer', 'Frontend Developer', 'DevOps / SRE', 'UX/UI Designer', 'Data Engineer / DBA', 'Security (SecOps)', 'Technical Writer']) {
      expect(labels).toContain(role)
    }
    expect(roleSelect.value).toBe('BackendDeveloper')
  })
})

describe('AgentSettings for a Viewer', () => {
  beforeEach(() => {
    catalogue.models = [{ id: 'qwen3.6-flash', provider: 'qwen', tier: 'balanced', description: 'Qwen qwen3.6-flash' }]
    catalogue.agents = [{
      id: 7, company_id: 1, name: 'Dev Ana', role: 'Developer', persona: null, seniority: 'Senior', specialty: '',
      model: 'qwen3.6-flash', system_prompt: 'Write tests first.', token_budget: 500000, activity: null,
    }]
    useAppStore.setState({ companyId: 1, companyName: 'Routing Corp' })
  })

  afterEach(() => {
    catalogue.role = null
    useAppStore.setState({ companyId: null, companyName: null })
  })

  it('reads the agents but offers nothing to change them', () => {
    catalogue.role = 'Viewer'
    render(<AgentSettings />)

    expect(screen.getByRole('status')).toHaveTextContent('Only a Manager or the Owner changes them.')
    expect(screen.queryByRole('button', { name: 'New agent' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Delete/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Duplicate/ })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Dev Ana/ }))
    expect(screen.getByDisplayValue('Write tests first.')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
  })

  it('offers the changes to a Manager', () => {
    catalogue.role = 'Manager'
    render(<AgentSettings />)

    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New agent' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Dev Ana/ }))
    expect(screen.getByDisplayValue('Write tests first.')).toBeEnabled()
  })
})

describe('AgentSettings list', () => {
  const agent = (id: number, name: string, role: string, extra: Record<string, unknown> = {}) => ({
    id, company_id: 1, name, role, persona: null, seniority: 'Mid', specialty: '', model: '',
    system_prompt: '', token_budget: 500000, activity: null, ...extra,
  })

  beforeEach(() => {
    catalogue.models = []
    useAppStore.setState({ companyId: 1, companyName: 'Routing Corp' })
  })

  afterEach(() => {
    catalogue.agents = []
    useAppStore.setState({ companyId: null, companyName: null })
  })

  it('lists one agent per role as a single list, named "Agents", without a panel per role', () => {
    catalogue.agents = [agent(1, 'Dev Ana', 'Developer'), agent(2, 'QA Quinn', 'QA')]
    render(<AgentSettings />)

    expect(screen.getByRole('heading', { level: 1, name: 'Agents' })).toBeInTheDocument()
    const list = screen.getByRole('list', { name: 'Current agents' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(2)
    // No role heading repeats the chip on each card.
    expect(screen.queryByRole('button', { name: 'QA Engineer', expanded: true })).not.toBeInTheDocument()
  })

  it('groups by role once a role has more than one agent', () => {
    catalogue.agents = [agent(1, 'Dev Ana', 'Developer'), agent(2, 'Dev Bo', 'Developer'), agent(3, 'QA Quinn', 'QA')]
    render(<AgentSettings />)
    expect(screen.getByRole('button', { name: 'Developer', expanded: true })).toBeInTheDocument()
  })

  it('keeps an unsaved draft when a role filter leaves its card visible (the layout follows every agent, not the filter)', () => {
    catalogue.agents = [
      agent(1, 'Dev Ana', 'Developer'), agent(2, 'Dev Bo', 'Developer'),
      agent(3, 'QA Quinn', 'QA', { system_prompt: 'Review carefully.' }),
    ]
    render(<AgentSettings />)

    fireEvent.click(screen.getByRole('button', { name: /QA Quinn/ }))
    fireEvent.change(screen.getByDisplayValue('Review carefully.'), { target: { value: 'Review every test.' } })
    expect(screen.getByText('Unsaved')).toBeInTheDocument()

    // Only QA is left: one agent shown, but the company still has a role with two, so it stays grouped.
    fireEvent.click(within(screen.getByRole('group', { name: 'Filter by role' })).getByRole('button', { name: /^QA/ }))
    expect(screen.queryByText('Dev Ana')).not.toBeInTheDocument()
    expect(screen.getByDisplayValue('Review every test.')).toBeInTheDocument()
    expect(screen.getByText('Unsaved')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'QA Engineer', expanded: true })).toBeInTheDocument()
  })

  it('says what the activity counts, and names the default model instead of a dash', () => {
    catalogue.agents = [
      agent(1, 'Dev Ana', 'Developer', { activity: { total_tasks: 2, last_run_at: null, total_cost_usd: 0, total_tokens: 10, avg_tokens: 5, last_model: null } }),
      agent(2, 'QA Quinn', 'QA'),
    ]
    render(<AgentSettings />)
    const [ana, quinn] = within(screen.getByRole('list', { name: 'Current agents' })).getAllByRole('listitem')
    expect(ana).toHaveTextContent('Worked on 2 tasks')
    // The record keeps tokens, not money: no "$0" as if the runs were free.
    expect(ana).not.toHaveTextContent('$0')
    expect(quinn).toHaveTextContent('Has not worked on a task yet')
    expect(quinn).toHaveTextContent('Default for role')
    expect(quinn).not.toHaveTextContent('—')
  })

  it('names each role as every other page does, and finds an agent by that name', () => {
    catalogue.agents = [agent(1, 'Ana', 'BackendDeveloper'), agent(2, 'Quinn', 'QA')]
    render(<AgentSettings />)
    const list = screen.getByRole('list', { name: 'Current agents' })
    expect(within(list).getByText('Backend Developer')).toBeInTheDocument()
    expect(within(list).queryByText('BackendDeveloper')).not.toBeInTheDocument()
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'qa eng' } })
    expect(within(list).getAllByRole('listitem')).toHaveLength(1)
    expect(within(list).getByText('Quinn')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('1 of 2 agents shown')
  })

  it('shows the agents first, and explains how a change takes effect only when asked', () => {
    catalogue.agents = [agent(1, 'Dev Ana', 'Developer')]
    render(<AgentSettings />)
    const toggle = screen.getByRole('button', { name: 'How a change takes effect' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByRole('list', { name: 'Current agents' }).compareDocumentPosition(toggle)
      & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    fireEvent.click(toggle)
    expect(screen.getByText('qwen3.6-flash')).toBeInTheDocument()
  })
})

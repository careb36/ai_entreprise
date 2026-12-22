import { fireEvent, render, screen, within } from '@testing-library/react'
import i18n, { createInstance } from 'i18next'
import { I18nextProvider } from 'react-i18next'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import Dashboard from './Dashboard'
import {
  useAnalyticsSummary, useCapabilities, useInitCompany, usePlanSelfImprovementSprint,
  useInbox, usePlanSprint, useQuotas, useSprintBoard, useSprints, useStartSprint,
} from '../hooks/useQueries'
import { useAppStore } from '../store/useAppStore'
import { useAgentStore } from '../store/agentStore'
import type { SprintPlanResponse } from '../services/api'
import es from '../i18n/es.json'

vi.mock('../hooks/useQueries', () => ({
  useAnalyticsSummary: vi.fn(),
  useCapabilities: vi.fn(),
  useInitCompany: vi.fn(),
  usePlanSelfImprovementSprint: vi.fn(),
  usePlanSprint: vi.fn(),
  useSprintBoard: vi.fn(),
  useStartSprint: vi.fn(),
  useInbox: vi.fn(),
  useQuotas: vi.fn(() => ({ data: [] })),
  useSprints: vi.fn(),
}))
// The planner lists the company's approved specifications; none here.
vi.mock('../services/specifications', () => ({ useSpecifications: vi.fn(() => ({ data: undefined })) }))

const plan: SprintPlanResponse = {
  sprint_name: 'External sprint name',
  goal: 'External sprint goal',
  scope_size: 'M',
  tasks: [{
    title: 'External task title',
    description: 'External task description',
    assignee: 'Developer',
    priority: 'high',
  }, {
    title: 'Custom producer task',
    description: 'External producer description',
    assignee: 'custom-agent',
    priority: 'low',
  }],
}

function mutation(overrides: Record<string, unknown> = {}) {
  return { isPending: false, error: null, reset: vi.fn(), mutateAsync: vi.fn(), ...overrides }
}

function renderDashboard(sprintId: number | null = null) {
  return render(
    <MemoryRouter>
      <Routes>
        <Route path="/" element={<Dashboard sprintId={sprintId} />} />
        <Route path="/sprints/23/board" element={<div data-testid="workspace" />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('Dashboard Spanish localization', () => {
  beforeEach(async () => {
    vi.clearAllMocks()
    i18n.addResourceBundle('es', 'translation', es, true, true)
    await i18n.changeLanguage('es')
    useAppStore.setState({ companyId: 42, companyName: null, activeSprintId: null })
    useAgentStore.setState({
      agentStates: {},
      isConnected: false,
      connect: vi.fn(),
      disconnect: vi.fn(),
    })
    vi.mocked(useSprintBoard).mockReturnValue({ data: undefined, isLoading: false } as never)
    vi.mocked(useAnalyticsSummary).mockReturnValue({ data: undefined } as never)
    vi.mocked(useCapabilities).mockReturnValue({ data: { agent_graph: true, memory: true }, isError: false, isPending: false } as never)
    vi.mocked(useInitCompany).mockReturnValue(mutation() as never)
    vi.mocked(usePlanSprint).mockReturnValue(mutation({ mutateAsync: vi.fn().mockResolvedValue(plan) }) as never)
    vi.mocked(usePlanSelfImprovementSprint).mockReturnValue(mutation({ mutateAsync: vi.fn().mockResolvedValue(plan) }) as never)
    vi.mocked(useStartSprint).mockReturnValue(mutation({ mutateAsync: vi.fn().mockResolvedValue({ sprint_id: 23 }) }) as never)
    vi.mocked(useQuotas).mockReturnValue({ data: [] } as never)
    vi.mocked(useInbox).mockReturnValue({ data: { blocked_tasks: [], proposals: [], pending_runs: 0, total: 0 } } as never)
    vi.mocked(useSprints).mockReturnValue({ data: [] } as never)
  })

  it('renders Spanish empty-state and scope labels without repeating the shell', () => {
    renderDashboard()

    // The sprint page names the sprint; the overview repeats no title of its own.
    expect(screen.queryByText('Centro de mando de sprints con IA')).not.toBeInTheDocument()
    expect(screen.getByText('No hay sprint activo')).toBeInTheDocument()
    expect(screen.getByText('Todavía no trabajó ningún agente en este sprint.')).toBeInTheDocument()
    expect(screen.getByText('Mediano · hasta 8 tareas')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'P' })).toHaveAttribute('title', 'Pequeño')
    expect(screen.getByRole('button', { name: 'G' })).toHaveAttribute('title', 'Grande')
    // The shell already reports backend health and owns company creation.
    expect(screen.queryByText('API del backend')).not.toBeInTheDocument()
    expect(screen.queryByText('Sistema en línea')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Nueva Fábrica' })).not.toBeInTheDocument()
    expect(screen.queryByText('Launch Sprint')).not.toBeInTheDocument()
    expect(screen.queryByText(/dashboard\./)).not.toBeInTheDocument()
  })

  it.each([
    { data: undefined, isError: false },
    { data: { agent_graph: true, memory: true }, isError: false },
    { data: { agent_graph: false, memory: false }, isError: false },
  ])('leaves navigation shortcuts to the shell and links only to agent management (%j)', capabilities => {
    vi.mocked(useCapabilities).mockReturnValue(capabilities as never)
    renderDashboard()
    expect(screen.getAllByRole('link').map(link => link.getAttribute('href'))).toEqual(['/agents'])
    expect(screen.getByRole('link', { name: 'Gestionar agentes' })).toHaveAttribute('href', '/agents')
  })

  it('translates the quota alert and links it to quotas', () => {
    vi.mocked(useQuotas).mockReturnValue({ data: [{ id: 1, unit: 'Engineering', used: 90, limit: 100 }] } as never)
    renderDashboard()
    expect(screen.getByText(/La cuota de tokens supera el 80/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Gestionar cuotas' })).toHaveAttribute('href', '/company/quotas')
    expect(screen.queryByText('Manage quotas')).not.toBeInTheDocument()
  })

  it('localizes populated summaries, split status and roles while preserving external data', () => {
    useAppStore.setState({ companyName: 'External company' })
    vi.mocked(useSprintBoard).mockReturnValue({
      data: {
        sprint: { sprint_name: 'External sprint', goal: 'External goal', status: 'needs_split', scope_size: 'S' },
        columns: { done: [{}], blocked: [{}], in_progress: [{}], todo: [{}] },
        total: 4,
      },
      isLoading: false,
    } as never)
    vi.mocked(useAnalyticsSummary).mockReturnValue({ data: { health_score: 55 } } as never)
    useAgentStore.setState({
      isConnected: true,
      agentStates: {
        Developer: { role: 'Developer', fsmState: 'active', currentActivity: '', color: '', lastSeen: '' },
        'custom-agent': { role: 'custom-agent', fsmState: 'idle', currentActivity: 'External activity', color: '', lastSeen: '' },
      },
    })
    renderDashboard(9)

    expect(screen.queryByRole('heading', { name: 'External company' })).not.toBeInTheDocument()
    // The name, status, size and goal are the sprint page's header's, not repeated here.
    expect(screen.queryByRole('heading', { name: 'External sprint' })).not.toBeInTheDocument()
    expect(screen.queryByText('External goal')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Progreso' })).toBeInTheDocument()
    // Each count once.
    expect(screen.getByText('1 de 4 tareas completadas')).toBeInTheDocument()
    expect(screen.getByText('1 bloqueada')).toBeInTheDocument()
    expect(screen.getByText('1 en progreso')).toBeInTheDocument()
    expect(screen.getByText('1 por hacer')).toBeInTheDocument()
    expect(screen.queryByText(/%/)).not.toBeInTheDocument()
    // One of four blocked: the health says so in words, whatever the score.
    expect(screen.getByText('Salud 55/100')).toBeInTheDocument()
    expect(screen.getByText('las tareas bloqueadas requieren atención')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: '2 agentes' })).toHaveTextContent('2')
    expect(screen.getByText('Desarrollador')).toBeInTheDocument()
    expect(screen.getByText('inactivo')).toBeInTheDocument()
    expect(screen.getByText('custom-agent')).toBeInTheDocument()
    expect(screen.getByText('External activity')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Revisar' })).toHaveAttribute('href', '/sprints/9/live')
    expect(screen.getByRole('link', { name: 'Gestionar agentes' })).toHaveAttribute('href', '/agents')
    expect(screen.queryByRole('link', { name: 'Vista en vivo' })).not.toBeInTheDocument()
  })

  it.each(['active', 'planned', 'completed', 'cancelled'])('offers no planner inside a %s sprint', status => {
    vi.mocked(useSprintBoard).mockReturnValue({
      data: { sprint: { id: 9, sprint_name: 'External sprint', status, scope_size: 'S' }, columns: { done: [{}] }, total: 1 },
      isLoading: false,
    } as never)
    renderDashboard(9)
    expect(screen.queryByRole('button', { name: 'Generar plan' })).not.toBeInTheDocument()
    expect(screen.queryByText('Iniciar sprint')).not.toBeInTheDocument()
  })

  it('puts what needs a person before the progress, with the recorded reason and a link to the task', () => {
    vi.mocked(useSprintBoard).mockReturnValue({
      data: {
        sprint: { id: 9, sprint_name: 'External sprint', status: 'completed', scope_size: 'S', integration_state: 'failed' },
        columns: {
          done: [{ id: 1, title: 'Finished task', observed: { waits_for_person: false, hold: null } }],
          blocked: [
            { id: 2, title: 'Write the strategy', observed: { waits_for_person: true, hold: { kind: 'person', reason: 'Too short' } } },
            { id: 3, title: 'Waits for a task', observed: { waits_for_person: false, hold: { kind: 'dependency', waiting_for: [2] } } },
          ],
        },
        total: 3,
      },
      isLoading: false,
    } as never)
    renderDashboard(9)
    const needs = screen.getByRole('region', { name: 'Necesita a una persona' })
    expect(within(needs).getAllByRole('listitem')).toHaveLength(2)
    const task = within(needs).getByRole('link', { name: /Write the strategy/ })
    expect(task).toHaveAttribute('href', '/sprints/9/tasks/2')
    expect(task).toHaveTextContent('Too short')
    expect(within(needs).getByRole('link', { name: /Integración fallida/ })).toHaveAttribute('href', '#sprint-integration')
    const progress = screen.getByRole('region', { name: 'Progreso' })
    expect(needs.compareDocumentPosition(progress) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('lists only agents in the team, and no agent at work on a sprint that is not running', () => {
    vi.mocked(useSprintBoard).mockReturnValue({
      data: { sprint: { id: 9, sprint_name: 'Closed sprint', status: 'completed', scope_size: 'S' }, columns: { done: [{}] }, total: 1 },
      isLoading: false,
    } as never)
    const seen = { fsmState: 'active' as const, currentActivity: 'Files written', color: '', lastSeen: '' }
    useAgentStore.setState({
      isConnected: true,
      agentStates: {
        Developer: { role: 'Developer', ...seen },
        dev: { role: 'dev', ...seen },
        System: { role: 'System', ...seen },
        Verifier: { role: 'Verifier', ...seen },
      },
    })
    renderDashboard(9)

    const list = screen.getByRole('list', { name: 'Agentes vistos en este sprint' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(1)
    expect(list).toHaveTextContent('Desarrollador')
    expect(screen.getByText('Nada de este sprint espera a una persona.')).toBeInTheDocument()
    expect(screen.queryByRole('img', { name: 'Trabajando' })).not.toBeInTheDocument()
    expect(screen.queryByText('Files written')).not.toBeInTheDocument()
  })

  it.each([
    ['en', 'No sprint data available'],
    ['es', 'No hay datos del sprint disponibles'],
  ])('says so when the sprint has no tasks in %s', async (language, empty) => {
    await i18n.changeLanguage(language)
    vi.mocked(useSprintBoard).mockReturnValue({
      data: { sprint: { id: 9, sprint_name: 'External sprint', status: 'active', scope_size: 'M' }, total: 0, columns: {} },
      isLoading: false,
    } as never)
    renderDashboard(9)
    expect(screen.getByText(empty)).toBeInTheDocument()
  })

  it('offers the blocked tasks of earlier sprints and sends the ticked ones along', async () => {
    const inboxData = {
        blocked_tasks: [
          { id: 7, title: 'Create testing strategy', assignee: 'QA', sprint_id: 1, sprint_name: 'Sprint 0', sprint_status: 'completed', reason: 'too short', triage: null, frozen: false, updated_at: null },
          { id: 8, title: 'Frozen one', assignee: 'QA', sprint_id: 1, sprint_name: 'Sprint 0', sprint_status: 'completed', reason: 'frozen', triage: null, frozen: true, updated_at: null },
          { id: 9, title: 'Needs a budget', assignee: 'QA', sprint_id: 1, sprint_name: 'Sprint 0', sprint_status: 'completed', reason: 'budget', triage: { decision: 'person', why: 'It needs a decision the team cannot make.', brief: '' }, frozen: false, updated_at: null },
          { id: 10, title: 'Write the parser', assignee: 'Developer', sprint_id: 1, sprint_name: 'Sprint 0', sprint_status: 'completed', reason: 'too short', triage: { decision: 'retry', why: 'Cut short, not wrong.', brief: 'Deliver every file in full.' }, frozen: false, updated_at: null },
        ],
        proposals: [], pending_runs: 0, total: 4,
    }
    vi.mocked(useInbox).mockReturnValue({ data: inboxData } as never)
    vi.mocked(useSprints).mockReturnValue({
      data: [
        { id: 3, sprint_name: 'Sprint 1', status: 'completed', goal: null, start_date: null, scope_size: 'S', total: 4, done: 3, blocked: 1, rework: 2, second_attempts: { total: 3, done: 2, briefed: 2, briefed_done: 2 }, architect_advice: { advised: { total: 0, done: 0, rework: 0 }, unadvised: { total: 0, done: 0, rework: 0 } } },
        // Still open: its second attempts have no outcome yet.
        { id: 4, sprint_name: 'Sprint 2', status: 'active', goal: null, start_date: null, scope_size: 'S', total: 2, done: 0, blocked: 0, rework: 0, second_attempts: { total: 2, done: 0, briefed: 2, briefed_done: 0 }, architect_advice: { advised: { total: 0, done: 0, rework: 0 }, unadvised: { total: 0, done: 0, rework: 0 } } },
      ],
    } as never)
    const startMutation = mutation({ mutateAsync: vi.fn().mockResolvedValue({ sprint_id: 23 }) })
    vi.mocked(useStartSprint).mockReturnValue(startMutation as never)
    const { rerender } = renderDashboard()

    fireEvent.change(screen.getByPlaceholderText('Describe el objetivo del sprint…'), { target: { value: 'User goal' } })
    fireEvent.click(screen.getByRole('button', { name: 'Generar plan' }))
    expect(await screen.findByText('Vista previa del plan')).toBeInTheDocument()

    const group = screen.getByRole('group', { name: 'Traer de vuelta tareas bloqueadas' })
    // What earlier second attempts did, beside the ScrumMaster's advice.
    expect(within(group).getByText('Hasta ahora se completaron 2 de 3 segundos intentos; con la consigna del Scrum Master, 2 de 2.')).toBeInTheDocument()
    const box = within(group).getByRole('checkbox', { name: 'Create testing strategy · Sprint 0' })
    expect(within(group).queryByRole('checkbox', { name: /Frozen one/ })).not.toBeInTheDocument()
    expect(box).not.toBeChecked()
    fireEvent.click(box)
    expect(box).toBeChecked()
    // The ScrumMaster's triage sits under each task; the one it recommends
    // retrying starts ticked, the one it left to a person does not.
    expect(within(group).getByText('Scrum Master: otro intento. Cut short, not wrong.')).toBeInTheDocument()
    expect(within(group).getByText('Scrum Master: que lo decida una persona. It needs a decision the team cannot make.')).toBeInTheDocument()
    expect(within(group).getByRole('checkbox', { name: /Write the parser/ })).toBeChecked()
    expect(within(group).getByRole('checkbox', { name: /Needs a budget/ })).not.toBeChecked()

    // An inbox refetch never overwrites what the person chose.
    fireEvent.click(within(group).getByRole('checkbox', { name: /Write the parser/ }))
    vi.mocked(useInbox).mockReturnValue({ data: { ...inboxData } } as never)
    rerender(
      <MemoryRouter>
        <Routes>
          <Route path="/" element={<Dashboard sprintId={null} />} />
          <Route path="/sprints/23/board" element={<div data-testid="workspace" />} />
        </Routes>
      </MemoryRouter>,
    )
    const again = screen.getByRole('group', { name: 'Traer de vuelta tareas bloqueadas' })
    expect(within(again).getByRole('checkbox', { name: /Write the parser/ })).not.toBeChecked()
    fireEvent.click(within(again).getByRole('checkbox', { name: /Write the parser/ }))

    fireEvent.click(screen.getByRole('button', { name: 'Iniciar sprint' }))
    expect(await screen.findByTestId('workspace')).toBeInTheDocument()
    expect(startMutation.mutateAsync).toHaveBeenCalledWith(expect.objectContaining({ carry_over_ids: [7, 10] }))
  })

  it('generates and launches a Spanish preview without translating API identifiers or freeform plan data', async () => {
    const planMutation = mutation({ mutateAsync: vi.fn().mockResolvedValue(plan) })
    const startMutation = mutation({ mutateAsync: vi.fn().mockResolvedValue({ sprint_id: 23 }) })
    vi.mocked(usePlanSprint).mockReturnValue(planMutation as never)
    vi.mocked(useStartSprint).mockReturnValue(startMutation as never)
    renderDashboard()

    fireEvent.change(screen.getByPlaceholderText('Describe el objetivo del sprint…'), { target: { value: 'User goal' } })
    fireEvent.click(screen.getByRole('button', { name: 'Generar plan' }))

    expect(await screen.findByText('Vista previa del plan')).toBeInTheDocument()
    expect(screen.getByText('External task description')).toBeInTheDocument()
    expect(screen.getByText('Desarrollador')).toBeInTheDocument()
    expect(screen.getByText('Alta')).toBeInTheDocument()
    expect(screen.getByText('custom-agent')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Regenerar' })).toBeInTheDocument()
    expect(screen.getByText('Revisa el plan, regénéralo si es necesario y después inicia el sprint.')).toBeInTheDocument()
    expect(planMutation.mutateAsync).toHaveBeenCalledWith({ company_id: 42, prompt: 'User goal', scope_size: 'M' })

    fireEvent.click(screen.getByRole('button', { name: 'Iniciar sprint' }))
    expect(await screen.findByTestId('workspace')).toBeInTheDocument()
    expect(startMutation.mutateAsync).toHaveBeenCalledWith(expect.objectContaining({
      company_id: 42,
      sprint_name: plan.sprint_name,
      goal: plan.goal,
      scope_size: 'M',
      backlog_items: plan.tasks,
    }))
    expect(useAppStore.getState().activeSprintId).toBe(23)
  })

  it('shows the autonomous planning preview and localized demo company fallback', async () => {
    useAppStore.setState({ companyId: null })
    const initMutation = mutation({ mutateAsync: vi.fn().mockResolvedValue({ company_id: 77 }) })
    const autoMutation = mutation({ mutateAsync: vi.fn().mockResolvedValue(plan) })
    vi.mocked(useInitCompany).mockReturnValue(initMutation as never)
    vi.mocked(usePlanSelfImprovementSprint).mockReturnValue(autoMutation as never)
    renderDashboard()

    fireEvent.click(screen.getByRole('button', { name: 'Mejorar automáticamente' }))
    expect(await screen.findByText('Vista previa del plan autónomo')).toBeInTheDocument()
    expect(screen.getByText(/Este plan se generó a partir del contexto del repositorio/)).toBeInTheDocument()
    expect(initMutation.mutateAsync).toHaveBeenCalledWith({ company_name: 'Empresa de demostración', default_scope_size: 'M' })
    expect(autoMutation.mutateAsync).toHaveBeenCalledWith({ company_id: 77, scope_size: 'M' })
  })

  it.each([
    [usePlanSprint, 'Planificando…'],
    [useStartSprint, 'Iniciando…'],
    [usePlanSelfImprovementSprint, 'Analizando…'],
  ] as const)('localizes pending mutation labels', (hook, label) => {
    vi.mocked(hook).mockReturnValue(mutation({ isPending: true }) as never)
    renderDashboard()
    expect(screen.getByRole('button', { name: label })).toBeDisabled()
  })

  it('localizes the loading state and generic failure while preserving external error messages', () => {
    vi.mocked(useSprintBoard).mockReturnValue({ data: undefined, isLoading: true } as never)
    vi.mocked(useStartSprint).mockReturnValue(mutation({ error: 'failure' }) as never)
    const view = renderDashboard()
    expect(screen.getByText('Cargando datos del sprint...')).toBeInTheDocument()
    expect(screen.getByText('No se pudo iniciar el sprint')).toBeInTheDocument()

    vi.mocked(useStartSprint).mockReturnValue(mutation({ error: new Error('External service error') }) as never)
    view.rerender(<MemoryRouter><Dashboard sprintId={null} /></MemoryRouter>)
    expect(screen.getByText('External service error')).toBeInTheDocument()
  })

  it('uses English defaultValue text rather than dotted keys when resources are missing', async () => {
    const missingResources = createInstance()
    await missingResources.init({ lng: 'en', fallbackLng: false, resources: {} })
    render(
      <I18nextProvider i18n={missingResources}>
        <MemoryRouter><Dashboard sprintId={null} /></MemoryRouter>
      </I18nextProvider>,
    )
    expect(screen.getByText('No active sprint')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Generate Plan' })).toBeInTheDocument()
    expect(screen.getByPlaceholderText('Describe the sprint goal…')).toBeInTheDocument()
    expect(screen.queryByText(/dashboard\./)).not.toBeInTheDocument()
  })
})

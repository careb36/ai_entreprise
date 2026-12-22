import { act, fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { UnblockActions, UnblockPanel, useTaskUnblock } from './TaskUnblock'
import { useUpdateBacklogItem } from '../hooks/useQueries'
import { SEND_BACK_PREFIX, ACCEPT_COMMENT } from '../lib/sendBack'
import type { BacklogItem, TaskHold } from '../services/api'
import i18n from '../i18n'

vi.mock('../hooks/useQueries', () => ({ useUpdateBacklogItem: vi.fn() }))
const mutate = vi.fn()

function task(status: BacklogItem['status'], hold: TaskHold | null = null): BacklogItem {
  return {
    id: 5, sprint_id: 3, title: 'Docs', status, priority: 'high', comments: [],
    created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z',
    observed: { run_id: null, verdict: null, risk_tier: null, risk_areas: [], protected_paths: [], waits_for_person: hold !== null, hold },
  }
}

function Harness({ item, canManage = true }: { item: BacklogItem; canManage?: boolean }) {
  const unblock = useTaskUnblock(item, canManage)
  return <><header><UnblockActions unblock={unblock} /></header><UnblockPanel unblock={unblock} /></>
}

describe('unblocking a task from its header (issue #793, phase 6)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(useUpdateBacklogItem).mockReturnValue({ mutate, isPending: false, isError: false } as never)
  })

  it('sends a blocked task back to work with the reason the agent reads', () => {
    render(<Harness item={task('blocked', { kind: 'person', reason: 'Too short (99 words, minimum 180)' })} />)
    expect(screen.getByRole('region', { name: 'Why this task waits' })).toHaveTextContent('Blocked until a person acts')
    expect(screen.getByText('Too short (99 words, minimum 180)')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Send back to work' }))
    const reason = screen.getByLabelText(/What should the agent change/)
    expect(reason).toHaveFocus()
    const confirm = screen.getByRole('button', { name: 'Send back with this reason' })
    expect(confirm).toBeDisabled()
    fireEvent.change(reason, { target: { value: '  Write at least 180 words  ' } })
    fireEvent.click(confirm)
    expect(mutate).toHaveBeenCalledWith(
      { itemId: 5, data: { status: 'todo', comment: `${SEND_BACK_PREFIX}Write at least 180 words` } },
      expect.anything(),
    )
  })

  it("says the platform's reason in Spanish and keeps what it quotes as written", async () => {
    await act(async () => { await i18n.changeLanguage('es') })
    try {
      render(<Harness item={task('blocked', {
        kind: 'person', reason: 'Tests failed after 2 rework(s) — blocked for manual triage: 1 failed',
        message_key: 'serverText.gate.delivery_blocked', message_quote: '1 failed: test_b',
        message_params: { count: 2, problem: { text: 'tests failed', message_key: 'serverText.problem.tests_failed', message_params: {} } },
      })} />)
      const why = screen.getByRole('region', { name: 'Por qué espera esta tarea' })
      expect(why).toHaveTextContent('después de 2 retrabajos: fallaron las pruebas.')
      expect(why).not.toHaveTextContent('manual triage')
      expect(screen.getByText('1 failed: test_b')).toHaveAttribute('data-quote')
    } finally {
      await act(async () => { await i18n.changeLanguage('en') })
    }
  })

  it('offers Accept for a high-risk delivery QA approved', () => {
    render(<Harness item={task('blocked', { kind: 'risk_hold' })} />)
    fireEvent.click(screen.getByRole('button', { name: 'Accept' }))
    expect(mutate).toHaveBeenCalledWith({ itemId: 5, data: { status: 'done', comment: ACCEPT_COMMENT } })
  })

  it('offers no action to a viewer, nor on a task an operator froze, but still says why it waits', () => {
    const { unmount } = render(<Harness item={task('blocked', { kind: 'person' })} canManage={false} />)
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Why this task waits' })).toBeInTheDocument()
    unmount()
    render(<Harness item={task('blocked', { kind: 'frozen' })} />)
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Why this task waits' })).toHaveTextContent('Frozen by an operator')
  })

  it('says what the person can do, beside the recorded reason', () => {
    render(<Harness item={task('blocked', { kind: 'person', reason: 'Too short' })} />)
    const why = screen.getByRole('region', { name: 'Why this task waits' })
    expect(why).toHaveTextContent('Send it back to work with a reason, edit the request, or discard it.')
    expect(why).toHaveTextContent('Recorded reason: Too short')
    // The box keeps its padding and its tint: a fused class name lost both.
    expect(why).toHaveClass('px-4', 'bg-danger-subtle')
  })

  it.each([
    ['dependency', 'Blocked until the tasks it depends on are done'],
    ['retry_pending', 'the worker tries again on its own'],
    ['review_pending', 'the worker reviews again'],
  ] as const)('words the %s hold and asks nothing of a person', (kind, words) => {
    render(<Harness item={task('blocked', { kind })} />)
    const why = screen.getByRole('region', { name: 'Why this task waits' })
    expect(why).toHaveTextContent(words)
    expect(why).not.toHaveTextContent('discard it')
  })

  it('shows nothing for a task that is not blocked', () => {
    const { container } = render(<Harness item={task('in_progress')} />)
    expect(container.textContent).toBe('')
  })
})

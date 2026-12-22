import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { Plus, Trash2 } from 'lucide-react'
import { describe, expect, it, vi } from 'vitest'
import {
  Badge, Button, ButtonLink, Card, Checkbox, Disclosure, EmptyPanel, EmptyState, Field, Input, PageHeader, Select, StatusLabel, Table, Textarea,
  humanize, PRIORITY_LOOK,
} from '.'
import en from '../../i18n/en.json'
import es from '../../i18n/es.json'

// The base components of the redesign (issue #793). Plain strings stand for
// what a page passes from t().
describe('Button', () => {
  it('is a button that never submits by accident, in its variant and size', () => {
    const onClick = vi.fn()
    render(<form onSubmit={() => { throw new Error('submitted') }}><Button variant="primary" size="lg" onClick={onClick}>Save</Button></form>)
    const button = screen.getByRole('button', { name: 'Save' })
    expect(button).toHaveAttribute('type', 'button')
    expect(button.className).toContain('bg-accent-emphasis')
    expect(button.className).toContain('h-10')
    fireEvent.click(button)
    expect(onClick).toHaveBeenCalledOnce()
  })

  it('shows a spinner, says it is busy and refuses clicks while loading', () => {
    const onClick = vi.fn()
    render(<Button icon={Plus} loading onClick={onClick}>Add</Button>)
    const button = screen.getByRole('button', { name: 'Add' })
    expect(button).toBeDisabled()
    expect(button).toHaveAttribute('aria-busy', 'true')
    expect(button.querySelector('svg')).toHaveClass('animate-spin')
    fireEvent.click(button)
    expect(onClick).not.toHaveBeenCalled()
  })

  it('is square with only an icon, named by its label', () => {
    render(<Button icon={Trash2} variant="danger" size="sm" aria-label="Delete" />)
    const button = screen.getByRole('button', { name: 'Delete' })
    expect(button.className).toContain('w-7')
    expect(button.className).toContain('bg-danger-emphasis')
  })

  it('renders a router link that looks like a button', () => {
    render(<MemoryRouter><ButtonLink to="/sprints" variant="ghost">Sprints</ButtonLink></MemoryRouter>)
    expect(screen.getByRole('link', { name: 'Sprints' })).toHaveAttribute('href', '/sprints')
  })
})

describe('EmptyPanel', () => {
  it('is one line that opens its form, or only says it is empty', () => {
    const { rerender } = render(<EmptyPanel title="Secrets" note="None yet"><form aria-label="Add" /></EmptyPanel>)
    expect(screen.getByRole('region', { name: 'Secrets' })).toHaveTextContent('None yet')
    expect(screen.queryByRole('form')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Secrets' }))
    expect(screen.getByRole('form', { name: 'Add' })).toBeInTheDocument()
    rerender(<EmptyPanel title="Logs" note="None yet" />)
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Logs' })).toBeInTheDocument()
  })
})

describe('Badge and StatusLabel', () => {
  it('has a translated word for every priority, in both languages', () => {
    for (const locale of [en, es]) {
      expect(Object.keys(locale.kanbanBoard.priority).sort()).toEqual(Object.keys(PRIORITY_LOOK).sort())
    }
    expect(es.kanbanBoard.priority.high).toBe('Alta')
    render(<StatusLabel vocabulary="priority" value="high" />)
    expect(screen.getByText(en.kanbanBoard.priority.high)).toBeInTheDocument()
  })

  it('shows a word in a tone, subtle or bold', () => {
    const { rerender } = render(<Badge tone="success">Verified</Badge>)
    expect(screen.getByText('Verified').parentElement?.className).toContain('bg-success-subtle')
    rerender(<Badge tone="danger" variant="bold">Refuted</Badge>)
    expect(screen.getByText('Refuted').parentElement?.className).toContain('bg-danger-emphasis')
    rerender(<Badge tone="brand">Acceptance</Badge>)
    expect(screen.getByText('Acceptance').parentElement?.className).toContain('bg-accent-subtle')
  })

  it('names a stored status in words with its icon, and makes an unknown one readable', () => {
    const { container, rerender } = render(<StatusLabel vocabulary="task" value="in_review" />)
    expect(screen.getByText('In Review')).toBeInTheDocument()
    expect(container.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    rerender(<StatusLabel vocabulary="sprint" value="integration_failed" />)
    expect(screen.getByText('Integration failed')).toBeInTheDocument()
    rerender(<StatusLabel vocabulary="task" value="waiting_on_vendor" />)
    expect(screen.getByText('Waiting on vendor')).toBeInTheDocument()
    expect(humanize('needs-a_person')).toBe('Needs a person')
  })
})

describe('Card', () => {
  it('is a section named by its title, with its actions', () => {
    render(<Card title="Run secrets" description="Write-only" actions={<Button>Add</Button>}>body</Card>)
    const section = screen.getByRole('region', { name: 'Run secrets' })
    expect(within(section).getByText('Write-only')).toBeInTheDocument()
    expect(within(section).getByRole('button', { name: 'Add' })).toBeInTheDocument()
  })

  it('draws a claim dashed and an observation solid', () => {
    const { container, rerender } = render(<Card variant="claim">claimed</Card>)
    expect(container.firstElementChild?.className).toContain('border-dashed')
    rerender(<Card>observed</Card>)
    expect(container.firstElementChild?.className).not.toContain('border-dashed')
  })
})

describe('Table', () => {
  const rows = [{ id: 1, name: 'Sprint 1', done: 3 }, { id: 2, name: 'Sprint 2', done: 1 }]

  it('lists rows under column headers, figures right-aligned', () => {
    render(<Table caption="Sprints" rowKey={row => row.id} rows={rows} columns={[
      { key: 'name', header: 'Name' },
      { key: 'done', header: 'Done', numeric: true },
      { key: 'actions', header: 'Actions', headerHidden: true, cell: row => <Button size="sm">{`Open ${row.name}`}</Button> },
    ]} />)
    const table = screen.getByRole('table', { name: 'Sprints' })
    expect(within(table).getAllByRole('columnheader').map(h => h.textContent)).toEqual(['Name', 'Done', 'Actions'])
    expect(within(table).getByRole('cell', { name: '3' })).toHaveClass('text-right')
    expect(within(table).getByRole('button', { name: 'Open Sprint 2' })).toBeInTheDocument()
  })

  it('shows its empty state inside the table', () => {
    render(<Table caption="Sprints" rowKey={(_, i) => i} rows={[]} columns={[{ key: 'name', header: 'Name' }]} empty="No sprints yet" />)
    expect(screen.getByRole('cell', { name: 'No sprints yet' })).toBeInTheDocument()
  })
})

describe('Field and its controls', () => {
  it('names the control by its label and describes it by its hint and error', () => {
    render(<Field label="View name" hint="Up to 120 characters" error="Required" required><Input /></Field>)
    const input = screen.getByRole('textbox', { name: /View name/ })
    expect(input).toHaveAccessibleDescription('Up to 120 characters Required')
    expect(input).toHaveAttribute('aria-invalid', 'true')
    expect(input).toBeRequired()
    expect(screen.getByRole('alert')).toHaveTextContent('Required')
  })

  it('wires a select and a textarea the same way', () => {
    render(<>
      <Field label="Shared with"><Select defaultValue="private"><option value="private">Only me</option></Select></Field>
      <Field label="Reason" hint="The agent reads it"><Textarea /></Field>
    </>)
    expect(screen.getByRole('combobox', { name: 'Shared with' })).toHaveValue('private')
    expect(screen.getByRole('textbox', { name: 'Reason' })).toHaveAccessibleDescription('The agent reads it')
  })

  it('toggles a checkbox from anywhere on its label, with its description', () => {
    const onChange = vi.fn()
    render(<Checkbox label="Git branch per task" description="One branch for each task" onChange={onChange} />)
    const box = screen.getByRole('checkbox', { name: 'Git branch per task' })
    expect(box).toHaveAccessibleDescription('One branch for each task')
    fireEvent.click(screen.getByText('Git branch per task'))
    expect(onChange).toHaveBeenCalledOnce()
  })

  // Two `items-*` on one element resolve by the stylesheet's order, which
  // Tailwind 4 changed (issue #843): the caller's alignment replaces the default.
  it('is top-aligned unless the caller aligns it, never both', () => {
    render(<>
      <Checkbox label="Default" />
      <Checkbox label="Centred" className="items-center" />
    </>)
    const row = (name: string) => screen.getByRole('checkbox', { name }).parentElement
    expect(row('Default')).toHaveClass('items-start')
    expect(row('Centred')).toHaveClass('items-center')
    expect(row('Centred')).not.toHaveClass('items-start')
  })
})

describe('Disclosure', () => {
  it('keeps its content closed until it is opened, and says so', () => {
    render(<Disclosure summary="Save this view"><p>the form</p></Disclosure>)
    const toggle = screen.getByRole('button', { name: 'Save this view' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('the form')).not.toBeInTheDocument()
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('region', { name: 'Save this view' })).toHaveTextContent('the form')
  })

  it('can be controlled by its parent', () => {
    const onOpenChange = vi.fn()
    render(<Disclosure summary="Policy" open={false} onOpenChange={onOpenChange}><p>rules</p></Disclosure>)
    fireEvent.click(screen.getByRole('button', { name: 'Policy' }))
    expect(onOpenChange).toHaveBeenCalledWith(true)
    expect(screen.queryByText('rules')).not.toBeInTheDocument()
  })
})

describe('EmptyState and PageHeader', () => {
  it('puts the call to action inside the empty state', () => {
    render(<EmptyState title="No sprints yet" description="Plan the first one." actions={<Button variant="primary">Plan a sprint</Button>} />)
    expect(screen.getByText('No sprints yet')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Plan a sprint' })).toBeInTheDocument()
  })

  it('shows the title, its status line and the actions', () => {
    render(<PageHeader title="Sprint 2" meta={<Badge>Completed</Badge>} actions={<Button variant="primary">New sprint</Button>} />)
    expect(screen.getByRole('heading', { level: 1, name: 'Sprint 2' })).toBeInTheDocument()
    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New sprint' })).toBeInTheDocument()
  })
})

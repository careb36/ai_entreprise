import { act, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import CompanyNew from './CompanyNew'
import { SLOW_AFTER_MS } from './companyNew/useSlow'
import { api, ApiError, type InitCompanyResponse } from '../services/api'

const STILL = /^Still working\./
const alerts = () => screen.getAllByRole('alert').map(alert => alert.textContent).join('\n')
const button = () => screen.getByRole('button', { name: /Creat(e|ing) (the )?company/ })

/** The wizard at its last step, with the creation just sent. */
function submit() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><CompanyNew /></MemoryRouter>
    </QueryClientProvider>,
  )
  const next = () => fireEvent.click(screen.getByRole('button', { name: 'Next →' }))
  next()
  fireEvent.change(screen.getByPlaceholderText('Acme Corp'), { target: { value: 'Acme' } })
  for (let step = 1; step < 4; step++) next()
  fireEvent.click(button())
}

describe('a company that takes long to create (issue #965)', () => {
  let alert: ReturnType<typeof vi.spyOn>

  beforeEach(() => {
    vi.useFakeTimers()
    alert = vi.spyOn(window, 'alert').mockImplementation(() => {})
    vi.spyOn(console, 'error').mockImplementation(() => {})
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

  it('says it is still working and keeps the button disabled, however long it takes', async () => {
    const init = vi.spyOn(api, 'initCompany').mockReturnValue(new Promise<InitCompanyResponse>(() => {}))
    submit()
    await pass(10) // the request is under way
    await pass(SLOW_AFTER_MS - 1_000)
    expect(screen.queryByText(STILL)).toBeNull()
    await pass(1_100)
    expect(screen.getByText(STILL)).toHaveAttribute('role', 'status')
    await pass(300_000)
    expect(screen.getByText(STILL)).toBeInTheDocument()
    expect(button()).toBeDisabled()
    fireEvent.click(button())
    expect(init).toHaveBeenCalledOnce()
  })

  it('sends the person to the company list when no answer came back', async () => {
    vi.spyOn(api, 'initCompany').mockRejectedValue(new ApiError(0, 'no answer'))
    const me = vi.spyOn(api, 'me').mockResolvedValue({ user_id: 1, email: 'a@example.com', full_name: 'A', memberships: [] })
    submit()
    await pass(10)
    expect(alerts()).toMatch(/it is not known whether the company was created/)
    expect(screen.queryByText(STILL)).toBeNull()
    expect(alert).not.toHaveBeenCalled()
    const list = screen.getByRole('link', { name: 'Check your company list' })
    expect(list).toHaveAttribute('href', '/companies/select')
    fireEvent.click(list)
    await pass(10)
    expect(me).toHaveBeenCalledOnce()
  })

  it('sends the same key until the company is created, and a new one once the form changes', async () => {
    vi.spyOn(api, 'me').mockResolvedValue({ user_id: 1, email: 'a@example.com', full_name: 'A', memberships: [] })
    const init = vi.spyOn(api, 'initCompany').mockRejectedValue(new ApiError(0, 'no answer'))
    submit()
    await pass(10)
    expect(alerts()).toMatch(/Send it again without changing anything/)

    init.mockRejectedValue(new ApiError(409, 'conflict', 'x', { code: 'idempotency_in_progress' }))
    fireEvent.click(button())
    await pass(10)
    expect(alerts()).toMatch(/^Your first attempt is still running/m)
    expect(alert).not.toHaveBeenCalled()

    const back = () => fireEvent.click(screen.getByRole('button', { name: /Back/ }))
    for (let step = 4; step > 1; step--) back()
    fireEvent.change(screen.getByPlaceholderText('Acme Corp'), { target: { value: 'Other' } })
    for (let step = 1; step < 4; step++) fireEvent.click(screen.getByRole('button', { name: 'Next →' }))
    fireEvent.click(button())
    await pass(10)

    const keys = init.mock.calls.map(call => call[1])
    expect(keys[0]).toBeTruthy()
    expect(keys[1]).toBe(keys[0])
    expect(keys[2]).toBeTruthy()
    expect(keys[2]).not.toBe(keys[0])
  })

  it("shows the server's reason when it refused", async () => {
    vi.spyOn(api, 'initCompany').mockRejectedValue(new ApiError(422, 'generic', 'forge_policy is not allowed here'))
    submit()
    await pass(10)
    expect(alerts()).toContain('Could not create the company: forge_policy is not allowed here')
    expect(screen.queryByRole('link', { name: 'Check your company list' })).toBeNull()
  })
})

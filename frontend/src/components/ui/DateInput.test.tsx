import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import i18n from 'i18next'
import es from '../../i18n/es.json'
import { DateInput, formatDate, parseDate } from './DateInput'

function Harness({ initial = '', onChange }: { initial?: string; onChange: (iso: string) => void }) {
  const [value, setValue] = useState(initial)
  return (
    <label>
      Since
      <DateInput value={value} onChange={iso => { setValue(iso); onChange(iso) }} max="2026-12-31" />
    </label>
  )
}

describe('DateInput', () => {
  afterEach(async () => { await act(() => i18n.changeLanguage('en')) })

  it('writes and reads a Spanish date as dd/mm/aaaa, whatever the browser', async () => {
    i18n.addResourceBundle('es', 'translation', es)
    await act(() => i18n.changeLanguage('es'))
    const onChange = vi.fn()
    render(<Harness initial="2026-11-30" onChange={onChange} />)
    const input = screen.getByLabelText('Since')
    expect(input).toHaveValue('30/11/2026')
    expect(input).toHaveAttribute('placeholder', 'dd/mm/aaaa')
    fireEvent.change(input, { target: { value: '01/12/2026' } })
    expect(onChange).toHaveBeenLastCalledWith('2026-12-01')
  })

  it('writes an English date month first and keeps the value ISO', () => {
    const onChange = vi.fn()
    render(<Harness initial="2026-11-30" onChange={onChange} />)
    const input = screen.getByLabelText('Since')
    expect(input).toHaveValue('11/30/2026')
    expect(input).toHaveAttribute('placeholder', 'mm/dd/yyyy')
    // A pasted ISO date reads as ISO.
    fireEvent.change(input, { target: { value: '2026-10-05' } })
    expect(onChange).toHaveBeenLastCalledWith('2026-10-05')
  })

  it('marks what is not a date, or past the limit, and sends nothing', () => {
    const onChange = vi.fn()
    render(<Harness onChange={onChange} />)
    const input = screen.getByLabelText('Since')
    fireEvent.change(input, { target: { value: '02/30/2026' } })
    expect(input).toHaveAttribute('aria-invalid', 'true')
    fireEvent.change(input, { target: { value: '01/05/2027' } })
    expect(input).toHaveAttribute('aria-invalid', 'true')
    expect(onChange).not.toHaveBeenCalled()
    fireEvent.change(input, { target: { value: '' } })
    expect(onChange).toHaveBeenLastCalledWith('')
    expect(input).not.toHaveAttribute('aria-invalid')
  })

  it('stops a form from submitting the previous date while the field holds no date', () => {
    const submitted = vi.fn()
    render(
      <form onSubmit={event => { event.preventDefault(); submitted() }}>
        <Harness initial="2026-11-30" onChange={vi.fn()} />
        <button type="submit">Save</button>
      </form>,
    )
    const input = screen.getByLabelText<HTMLInputElement>('Since')
    fireEvent.change(input, { target: { value: '01/05/2027' } })
    expect(input.validity.valid).toBe(false)
    expect(input.validationMessage).toBe('This date is outside the range allowed here.')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(submitted).not.toHaveBeenCalled()
    fireEvent.change(input, { target: { value: '13/45/2026' } })
    expect(input.validationMessage).toBe('Write a real date, like 11/30/2026.')
    fireEvent.change(input, { target: { value: '12/01/2026' } })
    expect(input.validity.valid).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(submitted).toHaveBeenCalledOnce()
  })

  it.each([
    ['2026-11-30', 'es', '30/11/2026'],
    ['2026-11-30', 'en', '11/30/2026'],
    ['bad', 'es', ''],
  ])('formats %s in %s as %s', (iso, language, text) => {
    expect(formatDate(iso, language)).toBe(text)
  })

  it.each([
    ['30/11/2026', 'es', '2026-11-30'],
    ['31/02/2026', 'es', null],
    ['11/30/2026', 'en', '2026-11-30'],
    ['30.11.26', 'es', null],
  ])('reads %s in %s as %s', (text, language, iso) => {
    expect(parseDate(text, language)).toBe(iso)
  })
})

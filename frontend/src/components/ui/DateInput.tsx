import { useEffect, useRef, useState, type InputHTMLAttributes } from 'react'
import { useTranslation } from 'react-i18next'
import { CalendarDays } from 'lucide-react'

type Part = 'day' | 'month' | 'year'

/** The order of day, month and year in a language's short date (`es`: day, month, year; `en`: month, day, year). */
export function dateOrder(language: string): Part[] {
  try {
    const parts = new Intl.DateTimeFormat(language, { day: '2-digit', month: '2-digit', year: 'numeric' })
      .formatToParts(new Date(2026, 10, 30))
      .map(part => part.type)
      .filter((type): type is Part => type === 'day' || type === 'month' || type === 'year')
    if (parts.length === 3) return parts
  } catch {
    // An unknown language falls back to the ISO order below.
  }
  return ['year', 'month', 'day']
}

/** An ISO date (`2026-11-30`) written the language's way (`30/11/2026`); '' for none or a bad value. */
export function formatDate(iso: string, language: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso)
  if (!match) return ''
  const value: Record<Part, string> = { year: match[1], month: match[2], day: match[3] }
  return dateOrder(language).map(part => value[part]).join('/')
}

/** A date typed the language's way, as ISO; null when it is not a real date. */
export function parseDate(text: string, language: string): string | null {
  const numbers = text.trim().split(/[/.\-\s]+/)
  if (numbers.length !== 3 || numbers.some(n => !/^\d+$/.test(n))) return null
  // A pasted ISO date (four digits first) reads as ISO in any language.
  const order: Part[] = numbers[0].length === 4 ? ['year', 'month', 'day'] : dateOrder(language)
  const value = Object.fromEntries(order.map((part, index) => [part, Number(numbers[index])])) as Record<Part, number>
  if (value.year < 1000 || value.year > 9999) return null
  const date = new Date(Date.UTC(value.year, value.month - 1, value.day))
  if (date.getUTCFullYear() !== value.year || date.getUTCMonth() !== value.month - 1 || date.getUTCDate() !== value.day) return null
  return date.toISOString().slice(0, 10)
}

/**
 * A date field written in the reader's language (`dd/mm/aaaa` in Spanish,
 * `mm/dd/yyyy` in English), whatever language the browser runs in: a native
 * `<input type="date">` follows the browser's, so a Spanish page showed
 * mm/dd/yyyy. The value stays ISO (`2026-11-30`) like the native input's;
 * the calendar button opens the browser's picker on a hidden native input.
 */
export function DateInput({ value, onChange, min, max, className = '', size = 'md', ...rest }: {
  value: string
  onChange: (iso: string) => void
  min?: string
  max?: string
  /** The width and placement of the field (`w-36`). */
  className?: string
  size?: 'sm' | 'md'
} & Omit<InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange' | 'type' | 'min' | 'max' | 'size'>) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const [text, setText] = useState(() => formatDate(value, language))
  const picker = useRef<HTMLInputElement>(null)
  const typed = text.trim() === '' ? '' : parseDate(text, language)
  const outOfRange = typed !== null && typed !== '' && ((min && typed < min) || (max && typed > max))
  const invalid = typed === null || Boolean(outOfRange)

  const field = useRef<HTMLInputElement>(null)
  const message = typed === null ? t('dateInput.invalid') : outOfRange ? t('dateInput.outOfRange') : ''

  // A value set from outside (a reset, the picker, another language) is shown again.
  useEffect(() => {
    setText(current => (parseDate(current, language) ?? '') === value ? current : formatDate(value, language))
  }, [value, language])

  // What is typed and not a date (or out of range) never reached `onChange`, so the
  // parent still holds the previous date: the field fails the form's own validation,
  // and a submit is stopped instead of sending that stale date.
  useEffect(() => {
    field.current?.setCustomValidity(message)
  }, [message])

  return (
    <span className={`relative inline-flex items-center ${className}`.trim()}>
      <input {...rest} ref={field} type="text" inputMode="numeric" autoComplete="off" value={text}
        placeholder={t('dateInput.placeholder')} aria-invalid={invalid || undefined}
        onChange={event => {
          const next = event.target.value
          setText(next)
          const iso = next.trim() === '' ? '' : parseDate(next, language)
          if (iso !== null && !(iso && ((min && iso < min) || (max && iso > max)))) onChange(iso)
        }}
        className={`input w-full pr-8 tabular-nums ${size === 'sm' ? 'control-sm' : ''}`} />
      <button type="button" aria-label={t('dateInput.calendar')}
        onClick={() => { try { picker.current?.showPicker() } catch { picker.current?.focus() } }}
        className="focus-ring absolute right-1 flex h-6 w-6 items-center justify-center rounded text-fg-muted hover:text-fg">
        <CalendarDays size={14} aria-hidden="true" />
      </button>
      <input ref={picker} type="date" tabIndex={-1} aria-hidden="true" aria-label={t('dateInput.calendar')} value={value} min={min} max={max}
        onChange={event => { onChange(event.target.value); setText(formatDate(event.target.value, language)) }}
        className="pointer-events-none absolute bottom-0 right-0 h-0 w-0 opacity-0" />
    </span>
  )
}

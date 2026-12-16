import {
  type AriaAttributes, createContext, forwardRef, useContext, useId, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from 'react'

interface FieldContext {
  id: string
  describedBy?: string
  invalid: boolean
  required: boolean
}

const Context = createContext<FieldContext | null>(null)

/**
 * A label, its control, a hint and an error, wired together: the label names
 * the control (`htmlFor`), the hint and the error describe it
 * (`aria-describedby`) and an error marks it invalid. The control is an
 * `Input`, `Select` or `Textarea` placed as the child; it reads the wiring
 * from the field. The label sits above the control on its own line, in
 * sentence case, so a two-word label never breaks beside a narrow control.
 */
export function Field({ label, hint, error, required = false, children, className = '', inline = false }: {
  label: ReactNode
  hint?: ReactNode
  error?: ReactNode
  required?: boolean
  children: ReactNode
  className?: string
  /** The label beside the control, for a toolbar; the hint and error still go below. */
  inline?: boolean
}) {
  const id = useId()
  const hintId = hint ? `${id}-hint` : undefined
  const errorId = error ? `${id}-error` : undefined
  const describedBy = [hintId, errorId].filter(Boolean).join(' ') || undefined
  return (
    <Context.Provider value={{ id, describedBy, invalid: Boolean(error), required }}>
      <div className={`${inline ? 'flex flex-wrap items-center gap-x-2 gap-y-1' : 'space-y-1.5'} ${className}`.trim()}>
        <label htmlFor={id} className={`block text-sm font-medium text-fg ${inline ? 'whitespace-nowrap' : 'break-words'}`}>
          {label}
          {required && <span aria-hidden="true" className="ml-0.5 text-danger">*</span>}
        </label>
        {children}
        {hint && <p id={hintId} className="w-full text-xs text-fg-muted">{hint}</p>}
        {error && <p id={errorId} role="alert" className="w-full text-xs text-danger">{error}</p>}
      </div>
    </Context.Provider>
  )
}

const CONTROL = 'rounded-md border bg-surface-raised text-fg placeholder:text-fg-subtle transition-colors '
  + 'motion-reduce:transition-none focus:outline-hidden focus:ring-1 disabled:cursor-not-allowed disabled:opacity-50'
const SIZES = { sm: 'h-7 px-2 text-xs', md: 'h-8 px-2.5 text-base', lg: 'h-10 px-3 text-base' } as const

/** Full width unless the caller gives a width of its own (`w-56`, `w-auto`). */
function width(className: string) {
  return /(^|\s)w-/.test(className) ? '' : 'w-full'
}

/** Top-aligned unless the caller aligns the row itself (`items-center`): two
 * `items-*` on one element resolve by the stylesheet's order, not the caller's. */
function alignment(className: string) {
  return /(^|\s)items-/.test(className) ? '' : 'items-start'
}

function controlState(invalid: boolean) {
  return invalid ? 'border-danger focus:border-danger focus:ring-danger' : 'border-border-strong focus:border-focus focus:ring-focus'
}

/** The wiring a control takes from its field, overridable by its own props. */
function useField(props: { id?: string; 'aria-describedby'?: string; 'aria-invalid'?: AriaAttributes['aria-invalid']; required?: boolean }) {
  const field = useContext(Context)
  return {
    id: props.id ?? field?.id,
    'aria-describedby': props['aria-describedby'] ?? field?.describedBy,
    'aria-invalid': props['aria-invalid'] ?? (field?.invalid || undefined),
    required: props.required ?? (field?.required || undefined),
    invalid: field?.invalid ?? false,
  }
}

type ControlSize = keyof typeof SIZES

/** A text input in the design system's control style (a 3:1 edge, the focus ring). */
export const Input = forwardRef<HTMLInputElement, Omit<InputHTMLAttributes<HTMLInputElement>, 'size'> & { size?: ControlSize }>(
  function Input({ size = 'md', className = '', ...props }, ref) {
    const { invalid, ...wiring } = useField(props)
    return <input ref={ref} {...props} {...wiring} className={`${CONTROL} ${width(className)} ${SIZES[size]} ${controlState(invalid)} ${className}`.trim()} />
  },
)

/** A native select (the keyboard and the screen reader keep the platform's behaviour), styled with a chevron. */
export const Select = forwardRef<HTMLSelectElement, Omit<SelectHTMLAttributes<HTMLSelectElement>, 'size'> & { size?: ControlSize }>(
  function Select({ size = 'md', className = '', children, ...props }, ref) {
    const { invalid, ...wiring } = useField(props)
    return (
      <select ref={ref} {...props} {...wiring}
        className={`${CONTROL} ${width(className)} ${SIZES[size]} ${controlState(invalid)} cursor-pointer appearance-none pr-8 ui-select-chevron ${className}`.trim()}>
        {children}
      </select>
    )
  },
)

/** A multi-line text input. */
export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(
  function Textarea({ className = '', rows = 3, ...props }, ref) {
    const { invalid, ...wiring } = useField(props)
    return <textarea ref={ref} rows={rows} {...props} {...wiring}
      className={`${CONTROL} ${width(className)} px-2.5 py-2 text-base leading-relaxed ${controlState(invalid)} ${className}`.trim()} />
  },
)

/**
 * A checkbox with its label beside it (clicking the words toggles it) and an
 * optional description under the words, read as the box's description. It
 * takes the accent colour; the platform draws the box, so the keyboard and
 * the screen reader keep its behaviour.
 */
export const Checkbox = forwardRef<HTMLInputElement, Omit<InputHTMLAttributes<HTMLInputElement>, 'type'> & {
  label: ReactNode
  description?: ReactNode
}>(function Checkbox({ label, description, className = '', disabled, id: ownId, ...props }, ref) {
  const generated = useId()
  const id = ownId ?? generated
  const descriptionId = `${id}-description`
  return (
    <div className={`flex ${alignment(className)} gap-2 ${disabled ? 'opacity-60' : ''} ${className}`.trim()}>
      <input ref={ref} id={id} type="checkbox" disabled={disabled} aria-describedby={description ? descriptionId : undefined} {...props}
        className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer rounded border-border-strong accent-accent-emphasis focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-offset-2 focus-visible:ring-offset-canvas disabled:cursor-not-allowed" />
      <div className="min-w-0">
        <label htmlFor={id} className={`block text-sm text-fg ${disabled ? 'cursor-not-allowed' : 'cursor-pointer'}`}>{label}</label>
        {description && <p id={descriptionId} className="mt-0.5 text-xs text-fg-muted">{description}</p>}
      </div>
    </div>
  )
})

import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react'
import { Link, type LinkProps } from 'react-router-dom'
import { Loader2, type LucideIcon } from 'lucide-react'

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger'
export type ButtonSize = 'sm' | 'md' | 'lg'

const BASE = 'inline-flex select-none items-center justify-center gap-1.5 whitespace-nowrap rounded-md font-medium '
  + 'transition-colors duration-150 motion-reduce:transition-none focus-visible:outline-hidden focus-visible:ring-2 '
  + 'focus-visible:ring-focus focus-visible:ring-offset-2 focus-visible:ring-offset-canvas '
  + 'disabled:cursor-not-allowed disabled:opacity-50 aria-disabled:cursor-not-allowed aria-disabled:opacity-50'

const VARIANTS: Record<ButtonVariant, string> = {
  primary: 'bg-accent-emphasis text-fg-on-emphasis shadow-sm hover:bg-accent-emphasis-hover',
  secondary: 'border border-border-strong bg-surface-raised text-fg hover:bg-surface-hover',
  ghost: 'text-fg-muted hover:bg-surface-hover hover:text-fg',
  danger: 'bg-danger-emphasis text-fg-on-emphasis shadow-sm hover:bg-danger-emphasis-hover',
}

// Control heights 28, 32 and 40 px; a button with only an icon is square.
const SIZES: Record<ButtonSize, { box: string; square: string; icon: number }> = {
  sm: { box: 'h-7 px-2.5 text-xs', square: 'h-7 w-7', icon: 13 },
  md: { box: 'h-8 px-3 text-sm', square: 'h-8 w-8', icon: 14 },
  lg: { box: 'h-10 px-4 text-base', square: 'h-10 w-10', icon: 16 },
}

/** The classes of a button, for an element that must look like one but is not a `<button>`. */
export function buttonClasses({ variant = 'secondary', size = 'md', iconOnly = false, className = '' }: {
  variant?: ButtonVariant
  size?: ButtonSize
  iconOnly?: boolean
  className?: string
} = {}): string {
  return `${BASE} ${VARIANTS[variant]} ${iconOnly ? SIZES[size].square : SIZES[size].box} ${className}`.trim()
}

type Common = {
  variant?: ButtonVariant
  size?: ButtonSize
  /** A lucide icon before the words; a spinner takes its place while `loading`. */
  icon?: LucideIcon
  /** An icon after the words (a chevron, an external-link mark). */
  trailingIcon?: LucideIcon
}

function Content({ icon: Icon, trailingIcon: Trailing, loading, size, children }: Common & { loading?: boolean; size: ButtonSize; children?: ReactNode }) {
  const px = SIZES[size].icon
  return (
    <>
      {loading
        ? <Loader2 size={px} aria-hidden="true" className="shrink-0 animate-spin motion-reduce:animate-none" />
        : Icon && <Icon size={px} aria-hidden="true" className="shrink-0" />}
      {children}
      {Trailing && <Trailing size={px} aria-hidden="true" className="shrink-0" />}
    </>
  )
}

export type ButtonProps = Common & ButtonHTMLAttributes<HTMLButtonElement> & {
  /** Busy: the spinner shows, the button is disabled and says so (`aria-busy`). */
  loading?: boolean
}

/**
 * The one button (after GitHub Primer's and Linear's): a variant for its
 * weight on the page (one `primary` per view), a size, an optional icon and a
 * busy state. A button with only an icon needs an `aria-label`. `type`
 * defaults to "button", so a button inside a form never submits it by
 * accident.
 */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = 'secondary', size = 'md', icon, trailingIcon, loading = false, className = '', type = 'button', disabled, children, ...rest },
  ref,
) {
  const iconOnly = !children && (icon !== undefined || loading)
  return (
    <button ref={ref} type={type} disabled={disabled || loading} aria-busy={loading || undefined}
      className={buttonClasses({ variant, size, iconOnly, className })} {...rest}>
      <Content icon={icon} trailingIcon={trailingIcon} loading={loading} size={size}>{children}</Content>
    </button>
  )
})

/** A router link that looks like a button: navigation, never an action. */
export function ButtonLink({ variant = 'secondary', size = 'md', icon, trailingIcon, className = '', children, ...rest }: Common & LinkProps) {
  return (
    <Link className={buttonClasses({ variant, size, iconOnly: !children, className })} {...rest}>
      <Content icon={icon} trailingIcon={trailingIcon} size={size}>{children}</Content>
    </Link>
  )
}

import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { ArrowLeftRight, Check, ChevronsUpDown, Plus } from 'lucide-react'
import { useAppStore } from '../../store/useAppStore'
import { useAuthStore } from '../../store/useAuthStore'
import { useCurrentRole } from '../../hooks/useQueries'
import { useMenuButton } from './useMenuButton'

/** Up to two initials of a name, for an avatar square. */
export function initials(name: string): string {
  const words = name.trim().split(/[\s@._-]+/).filter(Boolean)
  return (words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? '?').slice(0, 2)).toUpperCase()
}

/**
 * The top of the sidebar: the active company, always in view, with the
 * person's role in it, and a menu to switch to another company or create one
 * (Linear's workspace switcher). Collapsed, only the company's initials show.
 */
export function CompanySwitcher({ collapsed }: { collapsed: boolean }) {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  const companyName = useAppStore(state => state.companyName)
  const user = useAuthStore(state => state.user)
  const memberships = useAuthStore(state => state.memberships)
  const canCreateCompany = useAuthStore(state => state.canCreateCompany)
  const role = useCurrentRole()
  const { open, buttonProps, menuProps } = useMenuButton('company-menu')
  const label = companyId !== null
    ? companyName || t('auth.companyPlaceholder', { id: companyId, defaultValue: 'Company {{id}}' })
    : user?.full_name || user?.email || t('auth.selectCompany', { defaultValue: 'Select a company' })
  const roleLabel = role ? t(`members.roles.${role}`, { defaultValue: role }) : null

  return (
    <div className="relative">
      {/* Named by what it shows (WCAG 2.2 SC 2.5.3): the company and the role,
          or, collapsed to the initials, the initials and the company. */}
      <button {...buttonProps} title={collapsed ? label : undefined}
        className={`focus-ring flex w-full items-center gap-2 rounded-md p-1.5 text-left transition-colors hover:bg-surface-hover motion-reduce:transition-none ${collapsed ? 'justify-center' : ''}`}>
        <span aria-hidden="true" className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-accent-emphasis text-xs font-semibold text-fg-on-emphasis">
          {initials(label)}
        </span>
        {collapsed && <span className="sr-only">{t('shell.initialsName', { initials: initials(label), name: label })}</span>}
        {!collapsed && (
          <>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-semibold text-fg">{label}</span>
              {roleLabel && <>{' '}<span className="block truncate text-xs text-fg-muted">{roleLabel}</span></>}
            </span>
            <ChevronsUpDown size={14} aria-hidden="true" className="shrink-0 text-fg-muted" />
          </>
        )}
      </button>
      {open && (
        <div {...menuProps} aria-label={label}
          className="absolute left-0 top-full z-50 mt-1 w-60 rounded-lg border border-border bg-surface-raised p-1 shadow-raised">
          <p className="px-2.5 pb-1 pt-1.5 text-xs text-fg-muted">{t('shell.currentCompany')}</p>
          <p className="flex items-center gap-2 px-2.5 pb-2 text-sm font-medium text-fg">
            <Check size={14} aria-hidden="true" className="shrink-0 text-accent" />
            <span className="truncate">{label}</span>
          </p>
          <div className="my-1 border-t border-border" role="separator" />
          {memberships.length > 1 && (
            <Link role="menuitem" to="/companies/select" className="menu-item flex items-center gap-2">
              <ArrowLeftRight size={14} aria-hidden="true" />{t('auth.switchCompany', { defaultValue: 'Switch company' })}
            </Link>
          )}
          {canCreateCompany && (
            <Link role="menuitem" to="/companies/new" className="menu-item flex items-center gap-2">
              <Plus size={14} aria-hidden="true" />{t('nav.newCompany', { defaultValue: 'New company' })}
            </Link>
          )}
        </div>
      )}
    </div>
  )
}

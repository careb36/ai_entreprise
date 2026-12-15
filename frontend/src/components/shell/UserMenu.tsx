import { Link, useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { Globe, LogOut, Mail, SunMoon, UserRound } from 'lucide-react'
import { useAuthStore } from '../../store/useAuthStore'
import { STORAGE_KEY_LANG } from '../../lib/constants'
import { initials } from './CompanySwitcher'
import { useMenuButton } from './useMenuButton'

/**
 * The person's menu at the end of the top bar (GitHub's avatar menu): who is
 * signed in, their account, invitations and appearance (the theme), the
 * language on a phone (the top bar has no room for it there) and Log out, no
 * longer under 33 other links.
 */
export function UserMenu() {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const user = useAuthStore(state => state.user)
  const logout = useAuthStore(state => state.logout)
  const { open, close, buttonProps, menuProps } = useMenuButton('user-menu')
  const name = user?.full_name || user?.email || t('shell.you')
  const nextLanguage = (i18n.resolvedLanguage || i18n.language).split('-')[0] === 'es' ? 'en' : 'es'

  return (
    <div className="relative">
      {/* The name starts with the initials it shows (WCAG 2.2 SC 2.5.3). */}
      <button {...buttonProps} aria-label={t('shell.userMenuButton', { initials: initials(name), name })} title={name}
        className="focus-ring flex h-8 w-8 items-center justify-center rounded-full border border-border-strong bg-surface-raised text-xs font-semibold text-fg hover:bg-surface-hover">
        <span aria-hidden="true">{initials(name)}</span>
      </button>
      {open && (
        <div {...menuProps} aria-label={t('shell.userMenu')}
          className="absolute right-0 top-full z-50 mt-1 w-64 max-w-[calc(100vw-1rem)] rounded-lg border border-border bg-surface-raised p-1 shadow-raised">
          <div className="px-2.5 py-2">
            <p className="truncate text-sm font-medium text-fg">{user?.full_name || name}</p>
            {user?.email && user.email !== user.full_name && <p className="truncate text-xs text-fg-muted">{user.email}</p>}
          </div>
          <div className="my-1 border-t border-border" role="separator" />
          <Link role="menuitem" to="/account" className="menu-item flex items-center gap-2">
            <UserRound size={14} aria-hidden="true" />{t('nav.account', { defaultValue: 'Account' })}
          </Link>
          <Link role="menuitem" to="/invitations" className="menu-item flex items-center gap-2">
            <Mail size={14} aria-hidden="true" />{t('nav.invitations', { defaultValue: 'Invitations' })}
          </Link>
          <Link role="menuitem" to="/settings/appearance" className="menu-item flex items-center gap-2">
            <SunMoon size={14} aria-hidden="true" />{t('settings.sections.appearance.label')}
          </Link>
          <button role="menuitem" type="button" className="menu-item flex items-center gap-2 md:hidden" onClick={() => {
            void i18n.changeLanguage(nextLanguage)
            try { localStorage.setItem(STORAGE_KEY_LANG, nextLanguage) } catch { /* the choice lasts this visit */ }
            close(true)
          }}>
            <Globe size={14} aria-hidden="true" />{t(`language.switchTo.${nextLanguage}`)}
          </button>
          <div className="my-1 border-t border-border" role="separator" />
          <button role="menuitem" type="button" className="menu-item flex items-center gap-2" onClick={() => {
            logout()
            navigate('/login', { replace: true })
          }}>
            <LogOut size={14} aria-hidden="true" />{t('auth.logout', { defaultValue: 'Log out' })}
          </button>
        </div>
      )}
    </div>
  )
}

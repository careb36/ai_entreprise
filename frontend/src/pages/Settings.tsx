import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { activeItem } from '../components/shell/navItems'
import { useSettingsSections } from '../components/shell/settingsSections'

/**
 * The Settings area (`/settings/:section`, issue #793 phase 4), after Vercel's
 * and GitHub's settings: a sub-navigation of every setting, grouped, the
 * danger zone last and apart, and one page per setting beside it, each with
 * its title, a line on what it changes and its one form. Below 1024px the
 * sub-navigation is a menu above the page, so nothing scrolls sideways.
 */
export default function Settings() {
  const { t } = useTranslation()
  const groups = useSettingsSections()
  const location = useLocation()
  const navigate = useNavigate()
  const selectId = useId()
  const current = activeItem(location.pathname, groups.flatMap(group => group.items))

  return (
    <div className="settings-layout">
      <nav aria-label={t('settings.navLabel')} className="settings-nav">
        <div className="lg:hidden">
          <label htmlFor={selectId} className="mb-1.5 block text-sm font-medium text-fg">{t('settings.sectionLabel')}</label>
          <select id={selectId} className="select w-full" value={current?.to ?? ''}
            onChange={event => navigate(event.target.value)}>
            {current === null && <option value="" disabled>{t('settings.chooseSection')}</option>}
            {groups.map(group => (
              <optgroup key={group.id} label={group.label}>
                {group.items.map(item => <option key={item.to} value={item.to}>{item.label}</option>)}
              </optgroup>
            ))}
          </select>
        </div>
        <div className="hidden space-y-4 lg:block">
          <p className="px-2 text-md font-semibold text-fg">{t('nav.group.settings')}</p>
          {groups.map(group => (
            <div role="group" key={group.id} aria-labelledby={`settings-group-${group.id}`}
              className={group.id === 'danger' ? 'border-t border-border pt-4' : undefined}>
              {/* The danger zone's one link already says its name; its heading is for screen readers. */}
              <h2 id={`settings-group-${group.id}`}
                className={group.id === 'danger' ? 'sr-only' : 'mb-1 px-2 text-xs font-medium text-fg-muted'}>{group.label}</h2>
              <ul className="space-y-px">
                {group.items.map(item => {
                  const here = item === current
                  const Icon = item.icon
                  return (
                    <li key={item.to}>
                      <Link to={item.to} aria-current={here ? 'page' : undefined}
                        className={`sidebar-link ${here ? 'sidebar-link-current' : ''} ${group.id === 'danger' ? 'text-danger hover:text-danger' : ''}`}>
                        <Icon size={15} aria-hidden="true" className="shrink-0" />
                        <span className="min-w-0 truncate">{item.label}</span>
                      </Link>
                    </li>
                  )
                })}
              </ul>
            </div>
          ))}
        </div>
      </nav>
      <div className="settings-content">
        <Outlet />
      </div>
    </div>
  )
}

import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Monitor, Moon, Sun, type LucideIcon } from 'lucide-react'
import { PageHeader, SavedNote } from '../../components/ui'
import { THEME_CHOICES, type Theme, type ThemeChoice } from '../../lib/theme'
import { useThemeStore } from '../../store/useThemeStore'

const ICONS: Record<ThemeChoice, LucideIcon> = { system: Monitor, light: Sun, dark: Moon }

/**
 * A miniature of the page in one theme: its canvas, sidebar, a panel with
 * two lines of text and the primary button. It carries `data-theme`, so it is
 * drawn with that theme's own tokens whatever the page shows.
 */
function Miniature({ theme, className = '' }: { theme: Theme; className?: string }) {
  return (
    <span data-theme={theme} aria-hidden="true" className={`flex h-full min-w-0 flex-1 bg-canvas ${className}`}>
      <span className="w-1/4 border-r border-border bg-canvas-subtle" />
      <span className="flex flex-1 flex-col gap-1.5 p-2">
        <span className="flex flex-1 flex-col gap-1.5 rounded-sm border border-border bg-surface p-1.5">
          <span className="h-1.5 w-3/4 rounded-full bg-fg" />
          <span className="h-1.5 w-1/2 rounded-full bg-fg-muted" />
          <span className="mt-auto h-2.5 w-1/3 rounded-xs bg-accent-emphasis" />
        </span>
      </span>
    </span>
  )
}

/**
 * Settings → Appearance (docs/contexts/frontend.md, Themes): each person's
 * theme, System, Light or Dark, as GitHub's appearance settings offer it.
 * The choice is shown at once, kept for this person in this browser, and the
 * page says so; System follows the operating system as it changes.
 */
export function AppearanceSettings() {
  const { t } = useTranslation()
  const choice = useThemeStore(state => state.choice)
  const theme = useThemeStore(state => state.theme)
  const stored = useThemeStore(state => state.stored)
  const choose = useThemeStore(state => state.choose)
  const [changed, setChanged] = useState(false)
  const id = useId()

  return (
    <div className="space-y-4">
      <PageHeader title={t('settings.sections.appearance.label')} subtitle={t('settings.sections.appearance.description')} />
      <section className="panel space-y-3 p-4">
        <fieldset className="space-y-3">
          <legend className="text-sm font-semibold text-fg">{t('appearance.theme')}</legend>
          <div className="grid gap-3 sm:grid-cols-3">
            {THEME_CHOICES.map(option => {
              const Icon = ICONS[option]
              return (
                <label key={option}
                  className="flex cursor-pointer flex-col overflow-hidden rounded-lg border border-border-strong bg-surface-raised transition-colors hover:bg-surface-hover motion-reduce:transition-none has-[:checked]:border-accent has-[:checked]:shadow-[0_0_0_1px_var(--color-accent)] has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-focus has-[:focus-visible]:ring-offset-2 has-[:focus-visible]:ring-offset-surface">
                  <span className="flex h-20 border-b border-border">
                    {option === 'system'
                      ? <><Miniature theme="light" /><Miniature theme="dark" /></>
                      : <Miniature theme={option} />}
                  </span>
                  <span className="flex items-start gap-2 p-3">
                    <input type="radio" name="theme" value={option} checked={choice === option}
                      aria-labelledby={`${id}-${option}`} aria-describedby={`${id}-${option}-hint`}
                      onChange={() => { choose(option); setChanged(true) }}
                      className="mt-0.5 h-4 w-4 flex-shrink-0 focus-visible:outline-hidden" />
                    <span className="min-w-0">
                      <span className="flex items-center gap-1.5 text-sm font-medium text-fg">
                        <Icon size={14} aria-hidden="true" className="text-fg-muted" />
                        <span id={`${id}-${option}`}>{t(`appearance.choice.${option}.label`)}</span>
                      </span>
                      <span id={`${id}-${option}-hint`} className="mt-0.5 block text-xs text-fg-muted">{t(`appearance.choice.${option}.hint`)}</span>
                    </span>
                  </span>
                </label>
              )
            })}
          </div>
        </fieldset>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
          {choice === 'system' && <p>{t('appearance.followingSystem', { theme: t(`appearance.themeName.${theme}`) })}</p>}
          {changed && (stored
            ? <SavedNote>{t('appearance.saved')}</SavedNote>
            : <p role="status" className="text-warning">{t('appearance.notStored')}</p>)}
        </div>
      </section>
    </div>
  )
}

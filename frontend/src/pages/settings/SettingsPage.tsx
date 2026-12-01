import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Building2 } from 'lucide-react'
import { useCurrentRole } from '../../hooks/useQueries'
import { useAppStore } from '../../store/useAppStore'
import { EmptyState, PageHeader } from '../../components/ui'

/** The company and the reader's role, for a settings page's panels. */
export function useSettingsContext() {
  const companyId = useAppStore(state => state.companyId)
  const role = useCurrentRole()
  return { companyId, role, isOwner: role === 'Owner', canManage: role === 'Owner' || role === 'Manager' }
}

/**
 * One page of the Settings area (after Vercel's settings): its title, one
 * line on what it changes, then its one form. Without a company there is
 * nothing to set, and the page says so instead of its form.
 */
export function SettingsPage({ title, description, children }: {
  title: ReactNode
  description: ReactNode
  /** Rendered only once a company is chosen; it receives its id. */
  children: (companyId: number) => ReactNode
}) {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  return (
    <div className="space-y-4">
      <PageHeader title={title} subtitle={description} />
      {companyId === null
        ? <EmptyState icon={Building2} title={t('settings.noCompany')} dashed />
        : children(companyId)}
    </div>
  )
}

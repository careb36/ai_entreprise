import { useTranslation } from 'react-i18next'
import { CompanyNamePanel, DeleteCompanyPanel } from '../../components/CompanyAdminPanel'
import { SettingsPage, useSettingsContext } from './SettingsPage'

/** The company's name. */
export function GeneralSettings() {
  const { t } = useTranslation()
  const { isOwner } = useSettingsContext()
  return (
    <SettingsPage title={t('settings.sections.general.label')} description={t('settings.sections.general.description')}>
      {companyId => <CompanyNamePanel key={companyId} companyId={companyId} isOwner={isOwner} />}
    </SettingsPage>
  )
}

/**
 * The danger zone, alone at the foot of the Settings area (after GitHub's and
 * Vercel's): what cannot be undone, each behind its own typed confirmation.
 */
export function DangerZone() {
  const { t } = useTranslation()
  const { isOwner } = useSettingsContext()
  return (
    <SettingsPage title={t('settings.sections.danger.label')} description={t('settings.sections.danger.description')}>
      {companyId => <DeleteCompanyPanel key={companyId} companyId={companyId} isOwner={isOwner} />}
    </SettingsPage>
  )
}

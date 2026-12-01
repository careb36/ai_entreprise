import { useTranslation } from 'react-i18next'
import CapabilitiesPanel from '../../components/CapabilitiesPanel'
import CompanyLimitsPanel from '../../components/CompanyLimitsPanel'
import ForgePolicyPanel from '../../components/ForgePolicyPanel'
import GitWorkflowPanel from '../../components/GitWorkflowPanel'
import RunWindowPanel from '../../components/RunWindowPanel'
import { PageHeader } from '../../components/ui'
import { SettingsPage, useSettingsContext } from './SettingsPage'

/** How a sprint's work reaches the project's git: the workflow and the base branch. */
export function GitSettings() {
  const { t } = useTranslation()
  const { canManage } = useSettingsContext()
  return (
    <SettingsPage title={t('settings.sections.git.label')} description={t('settings.sections.git.description')}>
      {companyId => <GitWorkflowPanel key={companyId} companyId={companyId} canManage={canManage} />}
    </SettingsPage>
  )
}

/** Whether the company's git may contact an outside forge; saved as it is chosen. */
export function ForgeSettings() {
  const { t } = useTranslation()
  const { isOwner } = useSettingsContext()
  return (
    <SettingsPage title={t('settings.sections.forge.label')} description={t('settings.sections.forge.description')}>
      {companyId => <ForgePolicyPanel companyId={companyId} isOwner={isOwner} />}
    </SettingsPage>
  )
}

/** When work that can wait may start. */
export function RunWindowSettings() {
  const { t } = useTranslation()
  const { isOwner } = useSettingsContext()
  return (
    <SettingsPage title={t('settings.sections.runWindow.label')} description={t('settings.sections.runWindow.description')}>
      {companyId => <RunWindowPanel companyId={companyId} isOwner={isOwner} />}
    </SettingsPage>
  )
}

/** How much a task may spend. */
export function LimitsSettings() {
  const { t } = useTranslation()
  const { isOwner } = useSettingsContext()
  return (
    <SettingsPage title={t('settings.sections.limits.label')} description={t('settings.sections.limits.description')}>
      {companyId => <CompanyLimitsPanel companyId={companyId} isOwner={isOwner} />}
    </SettingsPage>
  )
}

/** What this deployment can do with its configuration: read-only, for every member. */
export function CapabilitiesSettings() {
  const { t } = useTranslation()
  return (
    <div className="space-y-4">
      <PageHeader title={t('settings.sections.capabilities.label')} subtitle={t('capabilities.hint')} />
      <CapabilitiesPanel />
    </div>
  )
}

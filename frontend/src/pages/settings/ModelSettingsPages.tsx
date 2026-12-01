import { useTranslation } from 'react-i18next'
import { CircleCheck, Cpu, Plug } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { CalibrationReport } from '../../components/CalibrationReport'
import ConsoleProducers from '../../components/ConsoleProducers'
import { ManagerPolicyPanel } from '../../components/ManagerPolicyPanel'
import ModelChoices from '../../components/ModelChoices'
import ModelConnections from '../../components/ModelConnections'
import RoutingPolicy from '../../components/RoutingPolicy'
import { modelsApi } from '../../services/models'
import { SettingsPage, useSettingsContext } from './SettingsPage'

/** The providers the company's agents reach (issue #356), with how many models each serves. */
export function ProvidersSettings() {
  const { t } = useTranslation()
  const { canManage } = useSettingsContext()
  return (
    <SettingsPage title={t('settings.sections.providers.label')} description={t('settings.sections.providers.description')}>
      {companyId => (
        <>
          <ProviderStats companyId={companyId} />
          <ModelConnections companyId={companyId} canManage={canManage} />
        </>
      )}
    </SettingsPage>
  )
}

function ProviderStats({ companyId }: { companyId: number }) {
  const { t } = useTranslation()
  const models = useQuery({
    queryKey: ['company-models', companyId],
    queryFn: () => modelsApi.companyModels(companyId),
  })
  const connections = models.data?.connections ?? []
  const modelCount = connections.reduce((n, c) => n + (c.models?.length ?? 0), 0)
  const validated = connections.filter(c => c.validation_ok === true).length
  return (
    <dl className="panel grid grid-cols-3 divide-x divide-border">
      {[
        { icon: Plug, value: connections.length, label: t('models.statConnections', { defaultValue: 'Connections' }) },
        { icon: Cpu, value: modelCount, label: t('models.statModels', { defaultValue: 'Models' }) },
        { icon: CircleCheck, value: validated, label: t('models.statValidated', { defaultValue: 'Validated' }) },
      ].map(({ icon: Icon, value, label }) => (
        <div key={label} className="px-3 py-2.5">
          <dt className="text-meta flex items-center gap-1"><Icon size={12} aria-hidden="true" />{label}</dt>
          <dd className="mt-0.5 text-lg font-semibold tabular-nums text-fg">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

/** The model each role runs, and the company's default; one Save. */
export function ModelsSettings() {
  const { t } = useTranslation()
  const { canManage } = useSettingsContext()
  return (
    <SettingsPage title={t('settings.sections.models.label')} description={t('settings.sections.models.description')}>
      {companyId => <ModelChoices companyId={companyId} canManage={canManage} />}
    </SettingsPage>
  )
}

/** The model chosen by a task's difficulty, beside what closed sprints measured. */
export function RoutingSettings() {
  const { t } = useTranslation()
  const { canManage } = useSettingsContext()
  return (
    <SettingsPage title={t('settings.sections.routing.label')} description={t('settings.sections.routing.description')}>
      {companyId => (
        <>
          <RoutingPolicy companyId={companyId} canManage={canManage} />
          <CalibrationReport companyId={companyId} />
        </>
      )}
    </SettingsPage>
  )
}

/** A terminal coding agent producing a role's tasks instead of the model. */
export function ProducersSettings() {
  const { t } = useTranslation()
  const { canManage } = useSettingsContext()
  return (
    <SettingsPage title={t('settings.sections.producers.label')} description={t('settings.sections.producers.description')}>
      {companyId => <ConsoleProducers companyId={companyId} canManage={canManage} />}
    </SettingsPage>
  )
}

/** What the Manager agent may decide alone (moved here from the Review page). */
export function AutonomySettings() {
  const { t } = useTranslation()
  const { canManage } = useSettingsContext()
  return (
    <SettingsPage title={t('settings.sections.autonomy.label')} description={t('settings.sections.autonomy.description')}>
      {companyId => <ManagerPolicyPanel companyId={companyId} canManage={canManage} />}
    </SettingsPage>
  )
}

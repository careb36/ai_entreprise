import { useTranslation } from 'react-i18next'
import { CircleCheck } from 'lucide-react'
import type { WorkspaceStatus } from '../../services/api'
import { ButtonLink, Panel } from '../../components/ui'

/**
 * The way from an empty company to its first sprint. Only the first step
 * shows as done, and only when the backend says the computer answers: what
 * the platform has not checked is never ticked.
 */
export function FirstSteps({ workspace }: { workspace?: WorkspaceStatus }) {
  const { t } = useTranslation()
  const connected = workspace?.connected === true
  const steps = [
    { id: 'computer', to: '/settings/folder', done: connected },
    { id: 'models', to: '/settings/providers', done: false },
    { id: 'sprint', to: '/sprints#plan-sprint', done: false },
  ] as const
  return (
    <Panel title={t('home.steps.title')} className="mb-5">
      <ol className="data-list">
        {steps.map((step, index) => (
          <li key={step.id} className="data-row flex flex-wrap items-center gap-x-3 gap-y-2">
            {step.done
              ? <CircleCheck size={20} role="img" aria-label={t('home.steps.done')} className="shrink-0 text-success" />
              : <span aria-hidden="true" className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-border-strong text-xs tabular-nums text-fg-muted">{index + 1}</span>}
            <div className="min-w-48 flex-1">
              <p className="text-sm font-medium text-fg">{t(`home.steps.${step.id}.title`)}</p>
              <p className="mt-0.5 text-xs text-fg-muted">{step.done ? t('home.steps.computer.connected') : t(`home.steps.${step.id}.hint`)}</p>
            </div>
            <ButtonLink to={step.to} size="sm" variant={step.id === 'sprint' ? 'primary' : 'secondary'}>{t(`home.steps.${step.id}.action`)}</ButtonLink>
          </li>
        ))}
      </ol>
    </Panel>
  )
}

import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { ArrowRight } from 'lucide-react'
import { ApiError } from '../services/api'

/** What a company lacks before its sprints run (`services/loop/preconditions.py`). */
export type StartNeed = 'project_folder' | 'acknowledgement'

const WHERE: Record<StartNeed, string> = {
  project_folder: '/settings/folder',
  acknowledgement: '/settings/sandbox',
}

/** What a refused start is missing, from the 409's own data; empty for any other error. */
export function startNeeds(error: unknown): StartNeed[] {
  if (!(error instanceof ApiError) || error.status !== 409) return []
  const data = error.data as { missing_project_folder?: boolean; missing_acknowledgements?: unknown[] } | undefined
  return [
    ...(data?.missing_project_folder ? ['project_folder' as const] : []),
    ...(data?.missing_acknowledgements?.length ? ['acknowledgement' as const] : []),
  ]
}

/** The page that settles *need*. */
export function StartNeedLink({ need, className = '' }: { need: StartNeed; className?: string }) {
  const { t } = useTranslation()
  return (
    <Link to={WHERE[need]} className={`inline-flex items-center gap-1 font-medium text-accent underline ${className}`.trim()}>
      {t(`startRefusal.${need}.link`)}<ArrowRight size={12} aria-hidden="true" />
    </Link>
  )
}

/** Why a sprint did not start and where to settle each thing it needs. */
export function StartRefusal({ needs }: { needs: StartNeed[] }) {
  const { t } = useTranslation()
  return (
    <div role="alert" className="space-y-1 rounded-md border border-warning/40 bg-warning-subtle p-2.5 text-xs text-fg">
      <p className="font-medium">{t('startRefusal.title')}</p>
      <ul className="space-y-1">
        {needs.map(need => (
          <li key={need}>{t(`startRefusal.${need}.why`)} <StartNeedLink need={need} /></li>
        ))}
      </ul>
    </div>
  )
}

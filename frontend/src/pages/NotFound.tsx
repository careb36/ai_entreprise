import { useTranslation } from 'react-i18next'
import { Compass } from 'lucide-react'
import { ButtonLink } from '../components/ui'

/** Any route the app does not know: the empty-state look, with the page's one `<h1>` and its one action. */
export default function NotFound() {
  const { t } = useTranslation()
  return (
    <div className="page-container flex min-h-96 items-center justify-center">
      <div className="empty-state w-full max-w-md rounded-lg border border-dashed border-border px-6">
        <Compass size={24} aria-hidden="true" className="empty-state-icon" />
        <p className="text-meta font-mono tabular-nums">404</p>
        <h1 className="page-title">{t('notFound.title')}</h1>
        <p className="empty-state-desc">{t('notFound.description')}</p>
        <ButtonLink to="/dashboard" variant="primary" className="mt-2">{t('notFound.backHome')}</ButtonLink>
      </div>
    </div>
  )
}

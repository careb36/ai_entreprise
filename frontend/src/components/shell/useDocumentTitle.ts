import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'

/**
 * The browser tab's title names the page shown (WCAG 2.2 SC 2.4.2, Page
 * Titled): "Sprints · La Fabrique" rather than the product's name on every
 * view, so the tab, the history and a screen reader's window list tell the
 * pages apart. *page* is the current destination's label, or null for the
 * product's name alone.
 */
export function useDocumentTitle(page: string | null) {
  const { t } = useTranslation()
  useEffect(() => {
    const product = t('auth.productName', { defaultValue: 'La Fabrique' })
    document.title = page ? t('shell.documentTitle', { page, product }) : product
  }, [page, t])
}

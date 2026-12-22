import { useLayoutEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { ChevronRight } from 'lucide-react'

export interface Crumb {
  label: string
  to?: string
}

/** Where the top bar shows the current page's trail (`shell/Topbar.tsx`). */
export const TRAIL_SLOT_ID = 'topbar-trail'

/**
 * Trail from a section to the current page. Inside the app it is drawn in the
 * top bar, in place of the section's name, so a page says where it is once;
 * without a top bar (a page rendered alone) it stays where it is written. On a
 * phone, which has no room for the trail, only the way back is shown: the
 * page's own heading names it. The last crumb is plain text and deliberately
 * carries no `aria-current`: the primary navigation owns the single
 * `aria-current="page"` marker on every route.
 */
export function Breadcrumbs({ items }: { items: Crumb[] }) {
  const { t } = useTranslation()
  const [slot, setSlot] = useState<HTMLElement | null>(() => document.getElementById(TRAIL_SLOT_ID))
  // The first load draws the page and the top bar together: look again once both are there.
  useLayoutEffect(() => setSlot(document.getElementById(TRAIL_SLOT_ID)), [])
  const lastLink = items.map(item => Boolean(item.to)).lastIndexOf(true)

  const trail = (
    <nav aria-label={t('nav.breadcrumb', { defaultValue: 'Breadcrumb' })} className={`min-w-0 ${slot ? 'text-sm' : 'text-base'}`}>
      <ol className={`flex min-w-0 items-center gap-1.5 text-fg-muted ${slot ? '' : 'flex-wrap'}`}>
        {items.map((item, index) => (
          <li key={`${index}-${item.label}`}
            className={`items-center gap-1.5 ${index === 0 ? 'shrink-0' : 'min-w-0'} ${slot && index !== lastLink ? 'hidden sm:flex' : 'flex'}`}>
            {index > 0 && <ChevronRight size={14} aria-hidden="true" className={`shrink-0 text-fg-subtle ${slot ? 'hidden sm:block' : ''}`} />}
            {slot && index === lastLink && <ChevronRight size={14} aria-hidden="true" className="shrink-0 rotate-180 text-fg-subtle sm:hidden" />}
            {item.to
              ? <Link to={item.to} className="focus-ring truncate rounded-sm transition-colors hover:text-fg motion-reduce:transition-none">{item.label}</Link>
              : <span className="truncate font-medium text-fg">{item.label}</span>}
          </li>
        ))}
      </ol>
    </nav>
  )
  return slot ? createPortal(trail, slot) : trail
}

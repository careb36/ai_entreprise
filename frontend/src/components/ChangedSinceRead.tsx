/** What an approval that did not happen says: the draft changed after the person read it, and what is different now. */
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import type { ChangedPart } from '../lib/sharedEdit'

function Lines({ title, lines }: { title: string; lines: string[] }) {
  if (lines.length === 0) return null
  return (
    <div>
      <p className="text-xs font-semibold text-fg-muted">{title}</p>
      <ul className="space-y-0.5 pl-4 text-fg">{lines.map((line, i) => <li key={i} className="whitespace-pre-wrap">{line}</li>)}</ul>
    </div>
  )
}

export function ChangedSinceRead<B extends object>({ changes, labels }: { changes: ChangedPart<B>[] | null; labels: Record<keyof B, string> }) {
  const { t } = useTranslation()
  const notice = useRef<HTMLDivElement>(null)
  useEffect(() => { if (changes) notice.current?.focus() }, [changes])
  if (!changes) return null
  return (
    <div ref={notice} tabIndex={-1} role="alert" className="alert-warning scroll-mt-20 flex-col items-start gap-2 text-sm">
      <p className="font-semibold">{t('changedSinceRead.title')}</p>
      {changes.map(({ part, gone, came }) => (
        <section key={String(part)} aria-label={labels[part]} className="w-full space-y-1">
          <h3 className="font-medium">{labels[part]}</h3>
          <Lines title={t('changedSinceRead.gone')} lines={gone} />
          <Lines title={t('changedSinceRead.came')} lines={came} />
          {gone.length + came.length === 0 && <p>{t('changedSinceRead.order')}</p>}
        </section>
      ))}
      <p>{t('changedSinceRead.again')}</p>
    </div>
  )
}

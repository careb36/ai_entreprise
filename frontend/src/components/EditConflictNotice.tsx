/**
 * What a form says when someone else saved its text while it was open (issue
 * #1038): nothing was saved; which of their changes are in the form now, and,
 * for each part both changed, their text beside the choice to use it.
 */
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import type { MetConflict } from '../hooks/useSharedEdit'
import { textLines } from '../lib/sharedEdit'

export function EditConflictNotice<B extends object>({ met, labels, onTakeTheirs }: {
  met: MetConflict<B> | null
  /** Each part's heading on the form. */
  labels: Record<keyof B, string>
  onTakeTheirs: () => void
}) {
  const { t } = useTranslation()
  const notice = useRef<HTMLDivElement>(null)
  const conflictMet = met?.conflict
  // Save is at the end of a long form and this at its start: take the person here.
  useEffect(() => { if (conflictMet) notice.current?.focus() }, [conflictMet])
  if (!met) return null
  const { conflict, taken, both, mine } = met
  const who = conflict.by ?? t('editConflict.someone')
  const names = (parts: (keyof B)[]) => parts.map(part => labels[part]).join(', ')
  return (
    <div ref={notice} tabIndex={-1} role="alert" className="alert-warning scroll-mt-20 flex-col items-start gap-2 text-sm">
      <p className="font-semibold">{t('editConflict.title', { who })}</p>
      {!mine ? <p>{t('editConflict.theirsLoaded')}</p> : (
        <>
          {taken.length > 0 && <p>{t('editConflict.taken', { parts: names(taken) })}</p>}
          <p>{both.length > 0 ? t('editConflict.both', { parts: names(both) }) : t('editConflict.review')}</p>
          {both.map(part => (
            <details key={String(part)} className="w-full">
              <summary className="cursor-pointer font-medium">{t('editConflict.theirPart', { part: labels[part] })}</summary>
              <ul className="mt-1 space-y-0.5 pl-4 text-fg">
                {textLines(conflict.theirs[part]).map((line, i) => <li key={i} className="whitespace-pre-wrap break-words">{line}</li>)}
                {textLines(conflict.theirs[part]).length === 0 && <li>{t('editConflict.empty')}</li>}
              </ul>
            </details>
          ))}
          <button type="button" className="btn btn-secondary btn-sm" onClick={onTakeTheirs}>{t('editConflict.takeTheirs')}</button>
        </>
      )}
    </div>
  )
}

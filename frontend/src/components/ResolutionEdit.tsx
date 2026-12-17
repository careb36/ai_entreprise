import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ShieldCheck } from 'lucide-react'
import type { ResolutionAcceptance, ResolutionClaim, ResolutionEditAsked } from '../services/integration'
import { Spinner } from './ui'

/** As the backend bounds a named drop's reason (`resolution_edit.MAX_DROP_REASON`). */
const REASON_MAX = 500

interface Candidate { path: string; side: 'ours' | 'theirs'; line: string }

const keyOf = (c: Candidate) => `${c.path}\u0000${c.side}\u0000${c.line}`

/** The texts to start from: the person's last edit when it was not committed, else DevOps's proposal. */
function startingTexts(claim: ResolutionClaim, accepted?: ResolutionAcceptance): Record<string, string[]> {
  const source = accepted?.edit && accepted.status !== 'committed' ? accepted.edit.files : claim.files
  return Object.fromEntries(source.map(f => [f.path, f.regions.map(text => text ?? '')]))
}

/**
 * Lines the person may name as dropped: those DevOps named, those the last
 * edit named, and those the daemon observed the last edit lose. The daemon
 * reported them; the person decides which to drop.
 */
function candidates(claim: ResolutionClaim, accepted?: ResolutionAcceptance): Candidate[] {
  const all: Candidate[] = claim.drops.map(d => ({ path: d.path, side: d.side, line: d.line }))
  if (accepted?.edit && accepted.status !== 'committed') {
    all.push(...accepted.edit.drops.map(d => ({ path: d.path, side: d.side, line: d.line })))
    for (const check of accepted.observed.file_checks) {
      for (const side of ['ours', 'theirs'] as const) {
        for (const line of check.lost?.[side] ?? []) if (check.path) all.push({ path: check.path, side, line })
      }
    }
  }
  const seen = new Set<string>()
  return all.filter(c => (seen.has(keyOf(c)) ? false : (seen.add(keyOf(c)), true)))
}

/**
 * A person edits DevOps's held proposal before accepting it (issue #781): the
 * text of each conflict region, and which lines the edit drops, with a reason.
 * The edit is the person's claim: the daemon checks it from the start, as it
 * checked DevOps's, and commits it only when it drops exactly the lines named
 * here; then the sprint is integrated again, so the suite, the type check and
 * the lint judge it. This only collects the edit.
 */
export function ResolutionEdit({ claim, accepted, pending, disabled, onSubmit, onCancel }: {
  claim: ResolutionClaim
  accepted?: ResolutionAcceptance
  pending: boolean
  disabled: boolean
  onSubmit: (edit: ResolutionEditAsked) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const hintId = useId()
  const [texts, setTexts] = useState(() => startingTexts(claim, accepted))
  const offered = candidates(claim, accepted)
  const [dropped, setDropped] = useState<Set<string>>(() => new Set(
    (accepted?.edit && accepted.status !== 'committed' ? accepted.edit.drops : []).map(d => keyOf(d)),
  ))
  const [reason, setReason] = useState(() => accepted?.edit?.drops[0]?.reason ?? '')
  const chosen = offered.filter(c => dropped.has(keyOf(c)))
  const reasonMissing = chosen.length > 0 && reason.trim() === ''

  const setRegion = (path: string, i: number, text: string) =>
    setTexts(current => ({ ...current, [path]: current[path].map((old, j) => (j === i ? text : old)) }))
  const toggle = (c: Candidate) => setDropped(current => {
    const next = new Set(current)
    if (next.has(keyOf(c))) next.delete(keyOf(c))
    else next.add(keyOf(c))
    return next
  })
  const submit = () => onSubmit({
    files: claim.files.map(f => ({ path: f.path, regions: texts[f.path] ?? [] })),
    drops: chosen.map(c => ({ ...c, reason: reason.trim() })),
  })

  return (
    <form className="space-y-2 rounded border border-surface-700 p-2" aria-describedby={hintId}
      onSubmit={e => { e.preventDefault(); submit() }}>
      <p id={hintId} className="text-xs text-fg-muted">{t('conflictResolution.edit.hint')}</p>
      {claim.files.map(file => file.regions.map((_text, i) => (
        <label key={`${file.path}-${i}`} className="block space-y-0.5">
          <span className="input-label">{t('conflictResolution.region', { path: file.path, number: i + 1 })}</span>
          <textarea className="input w-full font-mono text-xs" rows={Math.min(12, Math.max(3, (texts[file.path]?.[i] ?? '').split('\n').length))}
            spellCheck={false} value={texts[file.path]?.[i] ?? ''} onChange={e => setRegion(file.path, i, e.target.value)} />
        </label>
      )))}
      {offered.length > 0 && (
        <fieldset className="space-y-1">
          <legend className="input-label">{t('conflictResolution.edit.dropsTitle')}</legend>
          {offered.map(c => (
            <label key={keyOf(c)} className="flex items-start gap-2 text-xs text-fg">
              <input type="checkbox" checked={dropped.has(keyOf(c))} onChange={() => toggle(c)} />
              <span>
                {t('conflictResolution.edit.dropLine', { path: c.path, side: c.side })}{' '}
                <code className="font-mono">{c.line}</code>
              </span>
            </label>
          ))}
          {chosen.length > 0 && (
            <label className="block space-y-0.5">
              <span className="input-label">{t('conflictResolution.edit.reason')}</span>
              <input className="input w-full" maxLength={REASON_MAX} value={reason} onChange={e => setReason(e.target.value)} />
            </label>
          )}
        </fieldset>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button type="submit" className="btn-tool border border-warning/40 text-warning"
          disabled={pending || disabled || reasonMissing}>
          {pending ? <Spinner size={13} /> : <ShieldCheck size={13} aria-hidden="true" />}
          {t('conflictResolution.edit.submit')}
        </button>
        <button type="button" className="btn-tool" onClick={onCancel} disabled={pending}>
          {t('conflictResolution.edit.cancel')}
        </button>
      </div>
    </form>
  )
}

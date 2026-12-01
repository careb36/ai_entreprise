import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useMachineLabel } from '../../components/ui'

/** Deeper than this a claim is shown as its JSON text: a producer's nesting is not a layout. */
const MAX_DEPTH = 2

/** A string that reads as a file path (`src/app.py`, `README.md`), shown as code. */
function looksLikePath(value: string): boolean {
  return !/\s/.test(value) && (/[\\/]/.test(value) || /\.[A-Za-z0-9]{1,8}$/.test(value))
}

function jsonText(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

/**
 * One claimed value as a person reads it (issue #793, phase 6): text as text,
 * a list of paths as code chips, a list as a list, an object as labelled rows,
 * a yes/no as a word. Before, every value that was not a string came out as
 * raw JSON (`files [ "src/…" ]`). Agent output is untrusted: everything is
 * rendered as text, never as markup.
 */
function ClaimValue({ value, depth }: { value: unknown; depth: number }): ReactNode {
  const { t } = useTranslation()
  if (value === null || value === undefined || value === '') {
    return <span className="text-fg-subtle">{t('evidence.claimEmpty')}</span>
  }
  if (typeof value === 'boolean') return <span>{t(value ? 'common.yes' : 'common.no')}</span>
  // Every digit the producer stated: `toLocaleString()` keeps three fraction digits, so a
  // claimed 0.000123 read 0 and 0.99999 read 1. `String` is the shortest exact round-trip.
  if (typeof value === 'number') return <span className="tabular-nums">{String(value)}</span>
  if (typeof value === 'string') {
    return looksLikePath(value)
      ? <code className="break-all font-mono text-xs text-fg">{value}</code>
      : <span className="whitespace-pre-wrap break-words">{value.trim().replace(/\n{3,}/g, '\n\n')}</span>
  }
  if (depth > MAX_DEPTH) {
    return <pre className="overflow-x-auto whitespace-pre-wrap break-words font-mono text-xs text-fg-muted">{jsonText(value)}</pre>
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="text-fg-subtle">{t('evidence.claimEmptyList')}</span>
    if (value.every(item => typeof item === 'string' && looksLikePath(item))) {
      return (
        <ul className="flex flex-wrap gap-1" aria-label={t('evidence.claimPaths', { count: value.length })}>
          {value.map((item, index) => (
            <li key={`${item as string}-${index}`} className="chip max-w-full break-all border-dashed font-mono">{item as string}</li>
          ))}
        </ul>
      )
    }
    return (
      <ul className="list-disc space-y-1 pl-4 marker:text-fg-subtle">
        {value.map((item, index) => (
          <li key={index}><ClaimValue value={item} depth={depth + 1} /></li>
        ))}
      </ul>
    )
  }
  if (typeof value === 'object') {
    return <ClaimFields claims={value as Record<string, unknown>} depth={depth + 1} nested />
  }
  return <span>{String(value)}</span>
}

function ClaimFields({ claims, depth, nested = false }: { claims: Record<string, unknown>; depth: number; nested?: boolean }) {
  const label = useMachineLabel()
  const entries = Object.entries(claims).map(([key, value]) => ({ key, value, name: label('claimKey', key) }))
  return (
    <dl className={nested ? 'space-y-1.5 border-l border-dashed border-border-strong/60 pl-3' : 'space-y-3'}>
      {entries.map(({ key, value, name }) => (
        <div key={key} className="min-w-0">
          <dt title={key} className={nested ? 'text-xs text-fg-muted' : 'mb-0.5 text-xs font-semibold text-fg-muted'}>
            {name}
          </dt>
          <dd className="text-sm leading-relaxed text-fg">
            <ClaimValue value={value} depth={depth} />
          </dd>
        </div>
      ))}
    </dl>
  )
}

/** A producer's claims about its own run, each field named in words; the raw key is the label's tooltip. */
export function ClaimList({ claims }: { claims: Record<string, unknown> }) {
  return <ClaimFields claims={claims} depth={0} />
}

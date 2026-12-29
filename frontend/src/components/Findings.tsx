/**
 * The deterministic check's findings, as the specification and architecture
 * pages show them: a `Where` chip naming the element a finding is about
 * (`REQ-1.1`, `MOD-2`, `Q1`, …) and the blocking findings listed before the
 * warnings, each worded in the interface language by its code.
 */
import { useTranslation } from 'react-i18next'
import { AlertCircle } from 'lucide-react'
import { serverTextLine } from '../lib/serverText'
import type { Finding } from '../services/specifications'

export function Where({ where }: { where: string }) {
  return <code className="rounded-md bg-neutral-subtle px-1.5 py-0.5 font-mono text-xs leading-4 text-fg">{where}</code>
}

export function FindingList({ findings, severity }: { findings: Finding[]; severity: Finding['severity'] }) {
  const { t } = useTranslation()
  const own = findings.filter(f => f.severity === severity)
  if (own.length === 0) return null
  const blocking = severity === 'blocking'
  const label = blocking ? t('specifications.check.blocking') : t('specifications.check.warnings')
  return (
    <div>
      <h3 className={`mb-1.5 text-xs font-semibold ${blocking ? 'text-danger' : 'text-warning'}`}>{label}</h3>
      <ul aria-label={label} className="space-y-1.5">
        {own.map((finding, i) => (
          <li key={`${finding.where}-${finding.code}-${i}`} className="flex flex-wrap items-center gap-2 text-sm text-fg">
            <AlertCircle size={13} className={`flex-shrink-0 ${blocking ? 'text-danger' : 'text-warning'}`} aria-hidden="true" />
            <Where where={finding.where} />
            <span className="min-w-0 break-words">{serverTextLine(finding, finding.message)}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

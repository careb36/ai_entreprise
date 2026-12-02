import { Fragment } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { CircleCheck, CircleMinus, TriangleAlert } from 'lucide-react'
import { api } from '../services/api'
import type { CapabilityState } from '../services/api/system'
import { humanize, Panel } from './ui'

const STATE_LOOK: Record<CapabilityState['state'], { icon: typeof CircleCheck; className: string }> = {
  on: { icon: CircleCheck, className: 'text-success' },
  degraded: { icon: TriangleAlert, className: 'text-warning' },
  off: { icon: CircleMinus, className: 'text-fg-muted' },
}

/** An environment variable or a setting written in a reason (`AUDIT_SIGNING_KEY`, `EMBEDDING_PROVIDER=gemini`). */
const CONFIG_NAME = /\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+(?:=[^\s,;:]+)?)/g

/**
 * A reason as the backend wrote it, with each configuration name set apart as
 * code: a person reads the sentence, an operator still finds the exact name.
 */
export function ReasonText({ text }: { text: string }) {
  const parts = text.split(CONFIG_NAME)
  return (
    <>
      {parts.map((part, index) => index % 2 === 1
        ? <code key={index} className="rounded bg-neutral-subtle px-1 font-mono text-xs text-fg">{part}</code>
        : <Fragment key={index}>{part}</Fragment>)}
    </>
  )
}

/**
 * What this deployment can do with the configuration it has (issue #751): each
 * capability on, off or degraded, with the reason the backend or the LLM proxy
 * gives. Read from `/health/deep`; off by configuration is not a fault. A
 * capability reads by its name in words; its key stays beside it as code.
 */
export default function CapabilitiesPanel() {
  const { t } = useTranslation()
  const deep = useQuery({
    queryKey: ['health', 'deep'],
    queryFn: () => api.deepHealth(),
    staleTime: 60_000,
    retry: false,
  })
  const entries = Object.entries(deep.data?.capabilities ?? {})
    .map(([name, cap]) => ({ name, cap, label: t(`capabilities.names.${name.replace(/\./g, '_')}`, { defaultValue: humanize(name.replace(/\./g, ' ')) }) }))
    .sort((a, b) => a.label.localeCompare(b.label))

  return (
    <Panel title={t('capabilities.title')}>
      <div className="p-3 text-sm">
        {deep.isLoading ? (
          <p role="status" className="text-fg-muted">{t('capabilities.loading')}</p>
        ) : deep.isError || entries.length === 0 ? (
          <p role="alert" className="text-fg-muted">{t('capabilities.unavailable')}</p>
        ) : (
          <table className="w-full table-fixed">
            <thead>
              <tr className="text-left text-xs text-fg-muted">
                <th scope="col" className="w-2/5 py-1 font-medium sm:w-1/3">{t('capabilities.name')}</th>
                <th scope="col" className="w-28 py-1 font-medium">{t('capabilities.stateColumn')}</th>
                <th scope="col" className="hidden py-1 font-medium sm:table-cell">{t('capabilities.reason')}</th>
              </tr>
            </thead>
            <tbody>
              {entries.map(({ name, cap, label }) => {
                const look = STATE_LOOK[cap.state] ?? STATE_LOOK.off
                const Icon = look.icon
                return (
                  <tr key={name} className="border-t border-border align-top">
                    <td className="break-words py-2 pr-2">
                      <span className="block font-medium text-fg">{label}</span>
                      <code className="text-xs text-fg-subtle">{name}</code>
                      <span className="mt-1 block text-xs text-fg-muted sm:hidden"><ReasonText text={cap.reason} /></span>
                    </td>
                    <td className={`py-2 pr-2 ${look.className}`}>
                      <span className="inline-flex items-center gap-1">
                        <Icon size={13} aria-hidden="true" />
                        {t(`capabilities.state.${cap.state}`, { defaultValue: cap.state })}
                      </span>
                    </td>
                    <td className="hidden break-words py-2 text-fg-muted sm:table-cell"><ReasonText text={cap.reason} /></td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </div>
    </Panel>
  )
}

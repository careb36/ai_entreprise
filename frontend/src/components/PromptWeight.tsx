/**
 * Where a prompt's tokens go: each section's estimated tokens and share, over
 * the prompts the task worker sent for a run, a task or a sprint (#443).
 *
 * The numbers are the backend's own measure of what it sent (characters / 4),
 * kept on each run's evidence; they are an estimate and never the provider's
 * count, which the cost line beside them reports.
 */
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Layers } from 'lucide-react'
import { formatTokens, useSprintCost, type PromptSectionOutcome, type PromptWeight } from '../services/cost'

/** Why each section that records it was in the prompts or not (#438): how
 * many prompts carried it, and the named reasons the others went without. */
function SectionOutcomes({ outcomes }: { outcomes: Record<string, PromptSectionOutcome> }) {
  const { t } = useTranslation()
  const names = Object.keys(outcomes).sort()
  if (names.length === 0) return null
  return (
    <div className="space-y-0.5" data-testid="prompt-outcomes">
      <p className="text-xs font-medium text-fg-muted">{t('promptWeight.outcomes.title')}</p>
      <ul className="space-y-0.5">
        {names.map(name => {
          const outcome = outcomes[name]
          const reasons = Object.entries(outcome.omitted).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
          return (
            <li key={name} className="text-xs text-fg-muted">
              <span className="text-fg">{t(`promptWeight.section.${name}`, { defaultValue: name })}</span>
              {': '}
              {t('promptWeight.outcomes.included', { count: outcome.included })}
              {reasons.length > 0 && (
                <>
                  {'; '}
                  {t('promptWeight.outcomes.omitted')}{' '}
                  {reasons.map(([reason, count], index) => (
                    <span key={reason}>
                      {index > 0 && ', '}
                      {t('promptWeight.outcomes.reasonCount', {
                        reason: t(`promptWeight.reason.${reason}`, { defaultValue: reason }),
                        count,
                      })}
                    </span>
                  ))}
                </>
              )}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

export function PromptWeightBreakdown({ weight }: { weight: PromptWeight }) {
  const { t } = useTranslation()
  if (weight.calls === 0 || weight.sections.length === 0) {
    return <p className="text-xs text-fg-subtle">{t('promptWeight.none')}</p>
  }
  return (
    <div className="space-y-1" data-testid="prompt-weight">
      <p className="text-xs text-fg-subtle">
        {t('promptWeight.summary', {
          calls: weight.calls,
          tokens: formatTokens(weight.tokens),
          system: formatTokens(weight.system_tokens),
        })}
      </p>
      <ul className="space-y-1">
        {weight.sections.map(section => {
          const pct = Math.round(section.share * 100)
          return (
            <li key={section.name} className="grid grid-cols-[8rem_minmax(0,1fr)_6rem] items-center gap-2 text-xs">
              <span className="truncate text-fg" title={section.name}>
                {t(`promptWeight.section.${section.name}`, { defaultValue: section.name })}
              </span>
              <span className="h-1.5 overflow-hidden rounded-full bg-surface-700" aria-hidden="true">
                <span className="block h-full rounded-full bg-accent-emphasis" style={{ width: `${pct}%` }} />
              </span>
              <span className="text-right tabular-nums text-fg-muted">
                {t('promptWeight.tokensShare', { tokens: formatTokens(section.tokens), pct })}
                {section.cut > 0 && (
                  <span className="ml-1 text-warning" title={t('promptWeight.cutHint')}>
                    {t('promptWeight.cut', { count: section.cut })}
                  </span>
                )}
              </span>
            </li>
          )
        })}
      </ul>
      {weight.outcomes && <SectionOutcomes outcomes={weight.outcomes} />}
      <p className="text-xs text-fg-subtle">{t('promptWeight.estimateHint')}</p>
    </div>
  )
}

/** A collapsed line on a sprint that loads the sprint's prompt weight when opened. */
export function SprintPromptWeight({ sprintId }: { sprintId: number }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const { data, isLoading, isError } = useSprintCost(sprintId, open)
  return (
    <div className="mt-1">
      <button
        type="button"
        className="flex items-center gap-1 text-xs text-fg-muted hover:text-accent"
        aria-expanded={open}
        onClick={() => setOpen(value => !value)}
      >
        <Layers size={11} aria-hidden="true" />
        {open ? t('promptWeight.hide') : t('promptWeight.show')}
      </button>
      {open && (
        <div className="mt-1">
          {isLoading && <p className="text-xs text-fg-subtle">{t('promptWeight.loading')}</p>}
          {isError && <p className="text-xs text-danger">{t('promptWeight.error')}</p>}
          {data?.prompt_weight && <PromptWeightBreakdown weight={data.prompt_weight} />}
        </div>
      )}
    </div>
  )
}

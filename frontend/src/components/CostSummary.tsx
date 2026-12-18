/**
 * Tokens and cost of a run, a task or a sprint (`services/cost.ts`).
 *
 * The cost is shown as currency only when the backend priced every reported
 * turn; otherwise "price unknown" with the reason. Estimated tokens are shown
 * apart and labelled as such: they are never part of the cost. The prompt
 * cache's hit ratio is shown only over the turns whose provider reported it.
 */
import { useTranslation } from 'react-i18next'
import { Coins } from 'lucide-react'
import { formatCostCents, formatTokens, useRunCost, useTaskCost, type CostSummary as Cost, type PromptWeight } from '../services/cost'
import { PromptWeightBreakdown } from './PromptWeight'

function CostValue({ cost }: { cost: Cost }) {
  const { t, i18n } = useTranslation()
  const money = formatCostCents(cost.cost_cents, i18n.language)
  if (money !== null) return <span className="font-medium text-fg tabular-nums">{money}</span>
  const reason = cost.reason ?? 'price_unknown'
  return (
    <span className="text-warning" title={cost.unpriced_models.join(', ') || undefined}>
      {t(`cost.reason.${reason}`, { defaultValue: t('cost.priceUnknown') })}
    </span>
  )
}

/** One line: the cost, the reported tokens in and out, and the estimate apart. */
export function CostLine({ cost }: { cost: Cost }) {
  const { t } = useTranslation()
  return (
    <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-fg-muted" data-testid="cost-line">
      <Coins size={12} className="shrink-0" aria-hidden="true" />
      <CostValue cost={cost} />
      {cost.reported_turns > 0 && (
        <span className="tabular-nums">
          {cost.input_tokens + cost.output_tokens === cost.reported_tokens
            ? t('cost.tokensInOut', { input: formatTokens(cost.input_tokens), output: formatTokens(cost.output_tokens) })
            : t('cost.reportedTokens', { tokens: formatTokens(cost.reported_tokens) })}
        </span>
      )}
      {cost.estimated_tokens > 0 && (
        <span className="tabular-nums text-fg-subtle">
          {t('cost.estimatedTokens', { tokens: formatTokens(cost.estimated_tokens) })}
        </span>
      )}
      {typeof cost.cache_hit_ratio === 'number' && (
        <span className="tabular-nums" data-testid="cost-cache-hit">
          {t('cost.cacheHit', {
            ratio: Math.round(cost.cache_hit_ratio * 100),
            turns: cost.cache_reported_turns ?? 0,
            total: cost.reported_turns,
          })}
        </span>
      )}
    </p>
  )
}

/** The block on the run and task pages: the line, the models it priced and,
 * when the backend measured the prompts, where their tokens went (#443). */
export function CostCard({ cost, title, weight }: { cost: Cost; title: string; weight?: PromptWeight }) {
  const { t } = useTranslation()
  return (
    <section aria-label={title} className="card p-4 space-y-1">
      <h2 className="text-sm font-semibold text-fg">{title}</h2>
      <CostLine cost={cost} />
      {cost.models.length > 0 && (
        <p className="text-xs text-fg-subtle">
          {t('cost.models', { models: cost.models.join(', '), source: cost.price_source })}
        </p>
      )}
      {cost.estimated_tokens > 0 && (
        <p className="text-xs text-fg-subtle">{t('cost.estimatedHint')}</p>
      )}
      {weight && weight.calls > 0 && (
        <details className="pt-1">
          <summary className="cursor-pointer text-xs text-fg-muted">{t('cost.weightTitle')}</summary>
          <div className="mt-1"><PromptWeightBreakdown weight={weight} /></div>
        </details>
      )}
    </section>
  )
}

export function RunCostCard({ companyId, runId }: { companyId: number; runId: number }) {
  const { t } = useTranslation()
  const { data } = useRunCost(companyId, runId)
  return data ? <CostCard cost={data} title={t('cost.runTitle')} weight={data.prompt_weight} /> : null
}

export function TaskCostCard({ taskId }: { taskId: number }) {
  const { t } = useTranslation()
  const { data } = useTaskCost(taskId)
  return data ? <CostCard cost={data} title={t('cost.taskTitle')} weight={data.prompt_weight} /> : null
}

import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ChevronDown, ChevronRight, Coins } from 'lucide-react'
import { useSprints } from '../hooks/useQueries'
import { errorDetail } from '../services/api'
import { useSprintCost } from '../services/cost'
import { CostLine } from './CostSummary'
import { SprintPromptWeight } from './PromptWeight'
import { LoadError, LoadingRows, Panel } from './ui'

/**
 * What the sprint cost and how much was redone, read when opened: the cost (or
 * why it is unknown), the tokens, the prompt weight, the rework requests and
 * the company standard findings, which stay their own number (issue #700).
 */
export function SprintCostPanel({ sprintId, companyId }: { sprintId: number; companyId: number }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const regionId = useId()
  const query = useSprintCost(sprintId, open)
  const sprints = useSprints(open ? companyId : null)
  // An archived sprint is not in the list: its rework is then not shown, never as zero.
  const summary = sprints.data?.find(sprint => sprint.id === sprintId)
  const findings = summary?.standard_findings

  return (
    <Panel headingLevel={3}
      title={<span className="flex items-center gap-1.5"><Coins size={13} aria-hidden="true" className="text-fg-muted" />{t('sprintCost.title')}</span>}
      actions={(
        <button type="button" className="btn-tool" aria-expanded={open} aria-controls={regionId} onClick={() => setOpen(value => !value)}>
          {open ? <ChevronDown size={13} aria-hidden="true" /> : <ChevronRight size={13} aria-hidden="true" />}
          {open ? t('sprintCost.hide') : t('sprintCost.show')}
        </button>
      )}>
      <div id={regionId} hidden={!open} className="space-y-2 p-3">
        {open && (query.isLoading ? (
          <LoadingRows rows={1} label={t('sprintCost.loading')} />
        ) : query.isError ? (
          <LoadError onRetry={() => query.refetch()}>{t('sprintCost.loadError', { message: errorDetail(query.error) })}</LoadError>
        ) : query.data ? (
          <>
            <CostLine cost={query.data} />
            {query.data.models.length > 0 && (
              <p className="text-xs text-fg-muted">{t('cost.models', { models: query.data.models.join(', '), source: query.data.price_source })}</p>
            )}
            {summary && <p className="text-xs text-fg-muted">{t('sprints.reworkCount', { count: summary.rework })}</p>}
            {findings && findings.findings > 0 && (
              <p className="text-xs text-fg-muted">
                {t('sprints.standardFindings', { count: findings.findings, deliveries: findings.deliveries, perDelivery: findings.per_delivery })}
              </p>
            )}
            {query.data.turns > 0 && <SprintPromptWeight sprintId={sprintId} />}
          </>
        ) : null)}
      </div>
    </Panel>
  )
}

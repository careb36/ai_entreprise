import { useTranslation } from 'react-i18next'
import { Check } from 'lucide-react'

/**
 * Where the wizard is: each step as its number (a check once done) and its
 * name, the current one marked with `aria-current="step"`. Done, current and
 * to come differ by the mark and the weight, not by colour alone.
 */
export function StepIndicator({ current, steps }: { current: number; steps: string[] }) {
  const { t } = useTranslation()
  return (
    <ol aria-label={t('companyNew.stepsLabel')} className="flex items-center gap-1.5 overflow-x-auto">
      {steps.map((label, i) => {
        const done = i < current
        const now = i === current
        return (
          <li key={i} aria-current={now ? 'step' : undefined} className="flex min-w-0 flex-1 items-center gap-1.5 last:flex-none">
            <span className="flex flex-shrink-0 items-center gap-1.5 whitespace-nowrap">
              <span className={`flex h-6 w-6 items-center justify-center rounded-full text-xs font-semibold tabular-nums
                ${done ? 'bg-accent-emphasis text-fg-on-emphasis' : now ? 'bg-accent-emphasis text-fg-on-emphasis ring-2 ring-accent/40' : 'border border-surface-600 text-fg-muted'}`}>
                {done ? <Check size={12} aria-hidden="true" /> : i + 1}
              </span>
              <span className={`text-xs ${now ? 'font-semibold text-fg' : done ? 'text-fg' : 'text-fg-muted'}`}>
                {label}
              </span>
              {done && <span className="sr-only">{t('companyNew.stepDone')}</span>}
            </span>
            {i < steps.length - 1 && (
              <span aria-hidden="true" className={`h-px min-w-[0.75rem] flex-1 ${done ? 'bg-accent-emphasis' : 'bg-surface-700'}`} />
            )}
          </li>
        )
      })}
    </ol>
  )
}

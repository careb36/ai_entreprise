import { useId } from 'react'
import { useTranslation } from 'react-i18next'

/** Step 1: the company's name and the size of its sprints. */
export function CompanyStep({
  companyName, setCompanyName, scopeSize, setScopeSize,
}: {
  companyName: string
  setCompanyName: (value: string) => void
  scopeSize: 'S' | 'M' | 'L'
  setScopeSize: (value: 'S' | 'M' | 'L') => void
}) {
  const { t } = useTranslation()
  const id = useId()
  return (
  <div className="space-y-5">
    <div>
      <h2 className="mb-1 text-md font-semibold text-fg">{t('companyNew.companyDetails')}</h2>
      <p className="text-sm text-fg-muted">{t('companyNew.companyDescription')}</p>
    </div>

    <div>
      <label htmlFor={`${id}-name`} className="input-label">{t('companyNew.factoryName')} *</label>
      <input id={`${id}-name`} type="text" value={companyName} onChange={e => setCompanyName(e.target.value)}
        placeholder={t('companyNew.companyNamePlaceholder')} required className="input w-full text-md" autoFocus />
      {companyName.length > 0 && companyName.length < 2 && (
        <p className="mt-1 text-xs text-danger">{t('companyNew.nameTooShort')}</p>
      )}
    </div>

    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
      <div>
        <label htmlFor={`${id}-scope`} className="input-label">{t('companyNew.sprintLength')}</label>
        <select
          id={`${id}-scope`}
          value={scopeSize}
          onChange={e => setScopeSize(e.target.value as 'S' | 'M' | 'L')}
          className="select w-full"
        >
          <option value="S">{t('companyNew.scopes.S')}</option>
          <option value="M">{t('companyNew.scopes.M')}</option>
          <option value="L">{t('companyNew.scopes.L')}</option>
        </select>
        <p className="text-xs text-fg-muted mt-1">
          {t(`companyNew.scopeHints.${scopeSize}`)}
        </p>
      </div>
    </div>
  </div>
  )
}

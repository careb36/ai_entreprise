import { useState, type ChangeEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { ImageUp, Palette, Power, Save, Trash2 } from 'lucide-react'
import { errorDetail } from '../../services/api'
import {
  type DocTemplate, type Margins, type TemplateState, useDocumentationLogo, useDocumentationTemplate,
  useSaveDocumentationTemplate, useUploadDocumentationLogo,
} from '../../services/documentationTemplate'
import { Button, Disclosure, Field, FormActions, Input, LoadError, LoadingLine, SavedNote, Select, Textarea } from '../ui'

const SIDES: (keyof Margins)[] = ['top', 'right', 'bottom', 'left']

/** The file's bytes as base64, without the `data:` prefix. */
function readBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).replace(/^data:[^,]*,/, ''))
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(file)
  })
}

function History({ state }: { state: TemplateState }) {
  const { t } = useTranslation()
  if (state.history.length === 0) return null
  return (
    <div className="space-y-1">
      <h3 className="text-sm font-semibold text-fg">{t('documentation.template.history')}</h3>
      <ul className="space-y-0.5 text-xs text-fg-muted">
        {state.history.map(v => (
          <li key={v.version} className="tabular-nums">
            {t('documentation.template.versionLine', { version: v.version, by: v.set_by, at: v.set_at?.slice(0, 10) ?? '' })}
            {' · '}{v.template ? <span className="font-mono">{v.sha256.slice(0, 16)}</span> : t('documentation.template.off')}
          </li>
        ))}
      </ul>
    </div>
  )
}

function TemplateForm({ companyId, state, documentKeys }: { companyId: number; state: TemplateState; documentKeys: string[] }) {
  const { t } = useTranslation()
  const { schema, current } = state
  const [draft, setDraft] = useState<DocTemplate>(() => ({ ...schema.defaults, ...(current?.template ?? {}) }))
  const [order, setOrder] = useState((current?.template?.document_order ?? []).join('\n'))
  const [logoError, setLogoError] = useState<string | null>(null)
  const save = useSaveDocumentationTemplate(companyId)
  const upload = useUploadDocumentationLogo(companyId)
  const preview = useDocumentationLogo(companyId, draft.logo || undefined)
  const set = <K extends keyof DocTemplate>(key: K, value: DocTemplate[K]) => setDraft(d => ({ ...d, [key]: value }))

  const pickLogo = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    setLogoError(null)
    if (!file) return
    if (file.size > schema.logo.max_upload_bytes) {
      setLogoError(t('documentation.template.logoTooLarge', { bytes: schema.logo.max_upload_bytes }))
      return
    }
    upload.mutate(await readBase64(file), { onSuccess: logo => set('logo', logo.sha256) })
  }

  const submit = () => {
    const document_order = order.split(/[\s,]+/).map(k => k.trim()).filter(Boolean)
    const { logo, ...rest } = draft
    save.mutate({ ...rest, document_order, ...(logo ? { logo } : {}) })
  }

  const placeholders = (names: string[]) => names.map(n => `{${n}}`).join(' ')
  return (
    <form className="space-y-4" onSubmit={e => { e.preventDefault(); submit() }}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label={t('documentation.template.organisation')} required>
          <Input value={draft.organisation} maxLength={120} onChange={e => set('organisation', e.target.value)} />
        </Field>
        <Field label={t('documentation.template.referenceScheme')} hint={t('documentation.template.placeholders', { list: placeholders(schema.reference_placeholders) })}>
          <Input value={draft.reference_scheme} maxLength={80} onChange={e => set('reference_scheme', e.target.value)} />
        </Field>
        <Field label={t('documentation.template.pageSize')}>
          <Select value={draft.page_size} onChange={e => set('page_size', e.target.value)}>
            {schema.page_sizes.map(size => <option key={size} value={size}>{size}</option>)}
          </Select>
        </Field>
        <Field label={t('documentation.template.font')}>
          <Select value={draft.font_family} onChange={e => set('font_family', e.target.value)}>
            {schema.fonts.map(font => <option key={font} value={font}>{font}</option>)}
          </Select>
        </Field>
        <Field label={t('documentation.template.fontSize')}>
          <Input type="number" min={8} max={12} step={0.5} value={draft.font_size_pt} onChange={e => set('font_size_pt', Number(e.target.value))} />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label={t('documentation.template.headingColour')}>
            <Input type="color" value={draft.heading_colour.toLowerCase()} onChange={e => set('heading_colour', e.target.value)} />
          </Field>
          <Field label={t('documentation.template.tableHeaderColour')}>
            <Input type="color" value={draft.table_header_colour.toLowerCase()} onChange={e => set('table_header_colour', e.target.value)} />
          </Field>
        </div>
      </div>
      <p className="text-xs text-fg-muted">{t('documentation.template.contrastHint', { ratio: schema.min_contrast })}</p>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {SIDES.map(side => (
          <Field key={side} label={t(`documentation.template.margin.${side}`)}>
            <Input type="number" min={10} max={50} step={1} value={draft.margins_mm[side]}
              onChange={e => set('margins_mm', { ...draft.margins_mm, [side]: Number(e.target.value) })} />
          </Field>
        ))}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label={t('documentation.template.header')} hint={t('documentation.template.placeholders', { list: placeholders(schema.header_placeholders) })}>
          <Input value={draft.header} maxLength={160} onChange={e => set('header', e.target.value)} />
        </Field>
        <Field label={t('documentation.template.footer')} hint={t('documentation.template.headerFooterHint')}>
          <Input value={draft.footer} maxLength={160} onChange={e => set('footer', e.target.value)} />
        </Field>
      </div>
      <Field label={t('documentation.template.order')}
        hint={documentKeys.length > 0 ? t('documentation.template.orderHint', { keys: documentKeys.join(', ') }) : t('documentation.template.orderHintEmpty')}>
        <Textarea rows={3} value={order} onChange={e => setOrder(e.target.value)} className="font-mono" />
      </Field>
      <div className="space-y-2">
        <Field label={t('documentation.template.logo')}
          hint={t('documentation.template.logoHint', { formats: schema.logo.formats.join(', '), side: schema.logo.max_source_side })}
          error={logoError ?? (upload.isError ? t('documentation.template.logoError', { message: errorDetail(upload.error) }) : undefined)}>
          <Input type="file" accept="image/png,image/jpeg" disabled={!schema.logo.available || upload.isPending} onChange={pickLogo} />
        </Field>
        {draft.logo && (
          <div className="flex items-center gap-3">
            {preview.data && <img src={preview.data} alt={t('documentation.template.logoPreview')} className="h-12 w-auto rounded border border-border bg-surface p-1" />}
            <span className="font-mono text-xs text-fg-muted">{draft.logo.slice(0, 16)}</span>
            <Button size="sm" icon={Trash2} onClick={() => set('logo', '')}>{t('documentation.template.removeLogo')}</Button>
          </div>
        )}
        {upload.isPending && <p className="flex items-center gap-1 text-xs text-fg-muted"><ImageUp size={13} aria-hidden="true" />{t('documentation.template.uploading')}</p>}
      </div>
      {save.isError && <p role="alert" className="text-sm text-danger">{t('documentation.template.saveError', { message: errorDetail(save.error) })}</p>}
      <FormActions>
        <Button type="submit" variant="primary" icon={Save} loading={save.isPending && save.variables !== null}>{t('documentation.template.save')}</Button>
        {current && (
          <Button icon={Power} loading={save.isPending && save.variables === null} onClick={() => save.mutate(null)}>{t('documentation.template.turnOff')}</Button>
        )}
        {save.isSuccess && <SavedNote>{t('documentation.template.saved', { version: save.data.current?.version ?? 0 })}</SavedNote>}
      </FormActions>
    </form>
  )
}

/**
 * The company's documentation template (issue #694): how the DOCX and PDF
 * exports look. Every member sees the version in force, its sha256 and the
 * recent versions; an Owner edits it, uploads a logo the backend re-encodes,
 * saves a new version or turns templates off. The backend checks every field
 * and computes the digests; its refusal is shown as it says.
 */
export function TemplatePanel({ companyId, isOwner, documentKeys }: { companyId: number; isOwner: boolean; documentKeys: string[] }) {
  const { t } = useTranslation()
  const template = useDocumentationTemplate(companyId)
  const current = template.data?.current
  const description = current
    ? t('documentation.template.inForce', { version: current.version, sha256: current.sha256.slice(0, 16) })
    : t('documentation.template.none')
  return (
    <Disclosure summary={t('documentation.template.title')} description={description} icon={Palette}>
      {template.isLoading ? (
        <LoadingLine>{t('documentation.template.loading')}</LoadingLine>
      ) : template.isError ? (
        <LoadError>{t('documentation.template.loadError', { message: errorDetail(template.error) })}</LoadError>
      ) : template.data ? (
        <div className="space-y-4">
          <p className="text-xs text-fg-muted">{t('documentation.template.intro')}</p>
          {isOwner
            ? <TemplateForm companyId={companyId} state={template.data} documentKeys={documentKeys} />
            : <p className="text-sm text-fg-muted">{t('documentation.template.ownerOnly')}</p>}
          <History state={template.data} />
        </div>
      ) : null}
    </Disclosure>
  )
}

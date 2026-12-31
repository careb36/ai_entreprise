import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { BookOpen, Plus, ScanSearch } from 'lucide-react'
import { useCurrentRole } from '../hooks/useQueries'
import { useLintWiki, useWiki, useWikiPage, useWikiSettings, useWriteWikiPage } from '../hooks/useWiki'
import { WIKI_KINDS, errorDetail, type WikiKind, type WikiPageSummary } from '../services/api'
import { useAppStore } from '../store/useAppStore'
import { NOTHING_YET } from '../lib/sharedEdit'
import { WikiPageView, WikiStatusBadge } from '../components/WikiPageView'
import { Button, Checkbox, CountPill, EmptyState, Field, Input, LoadError, LoadingLine, PageHeader, Select } from '../components/ui'

const SLUG = /^[a-z0-9][a-z0-9-]{0,79}$/

/**
 * The project wiki: what the project knows, compiled by the agents from the
 * verified runs, the retrospectives and the sprint board, each statement with
 * its sources. A stale page is left out of prompts until it is revised; a
 * person's edit wins over the next compilation, which only proposes.
 */
export default function Wiki() {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  const role = useCurrentRole()
  const canManage = role === 'Owner' || role === 'Manager'
  const query = useWiki(companyId)
  const [selected, setSelected] = useState<string | null>(null)
  const pages = query.data?.pages ?? []
  const slug = selected ?? pages[0]?.slug ?? null
  const page = useWikiPage(companyId, slug)
  const [creating, setCreating] = useState(false)
  const manage = canManage && companyId !== null
  const newPage = manage
    ? <NewPage companyId={companyId} open={creating} setOpen={setCreating} onCreated={setSelected} />
    : null

  return (
    <div className="page-container space-y-4">
      <PageHeader title={t('wiki.title')} subtitle={t('wiki.subtitle')} />

      {query.isLoading ? (
        <LoadingLine>{t('wiki.loading')}</LoadingLine>
      ) : query.isError && !query.data ? (
        <LoadError onRetry={() => query.refetch()}>{t('wiki.loadError', { message: errorDetail(query.error) })}</LoadError>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[16rem_minmax(0,1fr)]">
          <aside className="space-y-3">
            <PageList pages={pages} selected={slug} onSelect={setSelected} />
            {manage && (
              <>
                {pages.length > 0 && newPage}
                <Settings companyId={companyId} writeToRepo={query.data?.settings.write_to_repo ?? false} />
              </>
            )}
          </aside>
          <div className="min-w-0">
            {!pages.length ? (
              creating ? newPage : (
                <EmptyState icon={BookOpen} title={t('wiki.empty')} dashed
                  description={manage ? t('wiki.emptyHint') : t('wiki.emptyViewer')}
                  actions={manage ? <Button variant="primary" icon={Plus} onClick={() => setCreating(true)}>{t('wiki.newPage')}</Button> : undefined} />
              )
            ) : page.isLoading ? (
              <LoadingLine>{t('wiki.loading')}</LoadingLine>
            ) : page.isError && !page.data ? (
              <p role="alert" className="alert-error">{t('wiki.loadError', { message: errorDetail(page.error) })}</p>
            ) : page.data && companyId !== null ? (
              <WikiPageView key={page.data.slug} page={page.data} readAgain={page.refetch} companyId={companyId} canManage={canManage} />
            ) : null}
          </div>
        </div>
      )}
    </div>
  )
}

function PageList({ pages, selected, onSelect }: { pages: WikiPageSummary[]; selected: string | null; onSelect: (slug: string) => void }) {
  const { t } = useTranslation()
  if (!pages.length) return null
  return (
    <nav aria-label={t('wiki.pages')} className="panel space-y-3 p-2">
      {WIKI_KINDS.map(kind => {
        const ofKind = pages.filter(p => p.kind === kind)
        if (!ofKind.length) return null
        return (
          <div key={kind}>
            <h2 className="flex items-center justify-between px-2 pb-1 text-xs font-semibold text-fg-muted">
              {t(`wiki.kindsPlural.${kind}`)}
              <CountPill count={ofKind.length} label={t('wiki.countLabel', { count: ofKind.length })} />
            </h2>
            <ul className="space-y-0.5">
              {ofKind.map(p => (
                <li key={p.slug}>
                  <button type="button" aria-current={p.slug === selected ? 'page' : undefined} onClick={() => onSelect(p.slug)}
                    className={`focus-ring flex w-full flex-col items-start gap-1 rounded-md px-2 py-1.5 text-left text-sm transition-colors hover:bg-surface-hover motion-reduce:transition-none ${
                      p.slug === selected ? 'bg-surface-hover text-fg ring-1 ring-inset ring-border-strong/60' : 'text-fg'}`}>
                    <span className="w-full truncate">{p.title}</span>
                    <WikiStatusBadge status={p.status} />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )
      })}
    </nav>
  )
}

function NewPage({ companyId, open, setOpen, onCreated }: {
  companyId: number
  open: boolean
  setOpen: (open: boolean) => void
  onCreated: (slug: string) => void
}) {
  const { t } = useTranslation()
  const write = useWriteWikiPage(companyId)
  const [slug, setSlug] = useState('')
  const [kind, setKind] = useState<WikiKind>('concept')
  const [title, setTitle] = useState('')
  if (!open) {
    return (
      <Button icon={Plus} className="w-full" onClick={() => setOpen(true)}>{t('wiki.newPage')}</Button>
    )
  }
  return (
    <form aria-label={t('wiki.newPage')} className="panel space-y-2 p-3" onSubmit={event => {
      event.preventDefault()
      write.mutate({ slug, data: { kind, title, body: '', made_from: NOTHING_YET } }, { onSuccess: () => { setOpen(false); onCreated(slug) } })
    }}>
      <Field label={t('wiki.slugLabel')} required>
        <Input size="sm" className="font-mono" value={slug} onChange={e => setSlug(e.target.value.toLowerCase())} pattern={SLUG.source} />
      </Field>
      <Field label={t('wiki.kindLabel')}>
        <Select size="sm" value={kind} onChange={e => setKind(e.target.value as WikiKind)}>
          {WIKI_KINDS.map(k => <option key={k} value={k}>{t(`wiki.kinds.${k}`)}</option>)}
        </Select>
      </Field>
      <Field label={t('wiki.titleLabel')} required>
        <Input size="sm" value={title} onChange={e => setTitle(e.target.value)} maxLength={200} />
      </Field>
      {write.isError && <p role="alert" className="alert-error text-xs">{t('wiki.saveError', { message: errorDetail(write.error) })}</p>}
      <div className="flex gap-2">
        <Button type="submit" variant="primary" size="sm" loading={write.isPending} disabled={!SLUG.test(slug)}>{t('wiki.create')}</Button>
        <Button variant="ghost" size="sm" onClick={() => setOpen(false)}>{t('common.cancel')}</Button>
      </div>
    </form>
  )
}

function Settings({ companyId, writeToRepo }: { companyId: number; writeToRepo: boolean }) {
  const { t } = useTranslation()
  const settings = useWikiSettings(companyId)
  const lint = useLintWiki(companyId)
  return (
    <section aria-label={t('wiki.settings')} className="panel space-y-2 p-3 text-xs">
      <Checkbox checked={writeToRepo} disabled={settings.isPending}
        onChange={e => settings.mutate(e.target.checked)} label={t('wiki.writeToRepo')} />
      <Button variant="ghost" size="sm" icon={ScanSearch} loading={lint.isPending} className="w-full" onClick={() => lint.mutate()}>
        {t('wiki.runLint')}
      </Button>
      {lint.isSuccess && (
        <p role="status" className="text-xs text-fg-muted">{t('wiki.lintDone', { count: Object.keys(lint.data.stale).length })}</p>
      )}
    </section>
  )
}

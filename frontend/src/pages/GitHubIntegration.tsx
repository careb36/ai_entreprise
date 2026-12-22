import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CircleCheck, Copy, Download, KeyRound, Plug, TriangleAlert } from 'lucide-react'
import { useBackfillGitHub, useCapabilities, useCreateGitHubBinding, useCurrentRole } from '../hooks/useQueries'
import {
  API_BASE,
  ApiError,
  errorDetail,
  type GitHubBinding,
  type GitHubInclusionRule,
} from '../services/api'
import { useAppStore } from '../store/useAppStore'
import { copyText } from '../lib/copyText'
import { AccessNotice, DateInput, PageHeader, Panel, Spinner } from '../components/ui'

const INCLUSION_RULES: GitHubInclusionRule[] = ['all', 'bots_only', 'non_bots']
const WEBHOOK_PATH = '/v1/integrations/github/webhook'

/** A random webhook secret (32 bytes, hex). */
export function generateWebhookSecret(): string {
  const bytes = new Uint8Array(32)
  crypto.getRandomValues(bytes)
  return Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')
}

/**
 * GitHub integration: bind a repository so its pull requests are recorded as
 * evidence through the webhook, and import past pull requests (Manager).
 * The API has no endpoint that lists existing bindings.
 */
export default function GitHubIntegration() {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  const role = useCurrentRole()
  const canManage = role === 'Owner' || role === 'Manager'

  return (
    <div className="page-container-reading space-y-4">
      <PageHeader
        title={t('github.title', { defaultValue: 'GitHub integration' })}
        subtitle={t('github.subtitle', { defaultValue: "Record each pull request of a repository as an agent run, verified like any other evidence." })}
      />
      {!canManage || companyId === null ? (
        <AccessNotice>
          {t('github.managerOnly', { role: role ?? '—', defaultValue: 'Connecting repositories requires the Manager or Owner role. Your role here is {{role}}.' })}
        </AccessNotice>
      ) : (
        <>
          <BindingForm companyId={companyId} />
          <BackfillForm companyId={companyId} />
        </>
      )}
    </div>
  )
}

function BindingForm({ companyId }: { companyId: number }) {
  const { t } = useTranslation()
  const bind = useCreateGitHubBinding()
  const [owner, setOwner] = useState('')
  const [repo, setRepo] = useState('')
  const [secret, setSecret] = useState(() => generateWebhookSecret())
  const [rule, setRule] = useState<GitHubInclusionRule>('all')
  const [bound, setBound] = useState<{ binding: GitHubBinding; secret: string } | null>(null)

  function submit() {
    if (!owner.trim() || !repo.trim() || !secret.trim()) return
    const webhookSecret = secret.trim()
    setBound(null)
    bind.mutate(
      { company_id: companyId, owner: owner.trim(), repo: repo.trim(), webhook_secret: webhookSecret, inclusion_rule: rule },
      {
        onSuccess: binding => {
          setBound({ binding, secret: webhookSecret })
          setOwner('')
          setRepo('')
          setSecret(generateWebhookSecret())
        },
      },
    )
  }

  const errorMessage = bind.error instanceof ApiError && bind.error.status === 409
    ? t('github.alreadyBound', { defaultValue: 'That repository is already connected.' })
    : t('github.bindError', { message: errorDetail(bind.error), defaultValue: 'Could not connect the repository: {{message}}' })

  return (
    <Panel title={t('github.bindTitle', { defaultValue: 'Connect a repository' })}>
      <div className="space-y-3 p-3">
        <form onSubmit={e => { e.preventDefault(); submit() }} className="space-y-3">
          <RepoFields owner={owner} repo={repo} onOwner={setOwner} onRepo={setRepo} />
          <label className="block">
            <span className="input-label">{t('github.secret', { defaultValue: 'Webhook secret' })}</span>
            <div className="flex gap-2">
              <input value={secret} onChange={e => setSecret(e.target.value)} required className="input flex-1 font-mono text-xs" />
              <button type="button" onClick={() => setSecret(generateWebhookSecret())} className="btn-tool border border-surface-700"
                title={t('github.newSecret', { defaultValue: 'Generate another secret' })}>
                <KeyRound size={13} aria-hidden="true" />
              </button>
            </div>
          </label>
          <label className="block">
            <span className="input-label">{t('github.rule', { defaultValue: 'Pull requests to record' })}</span>
            <select value={rule} onChange={e => setRule(e.target.value as GitHubInclusionRule)} className="select w-full sm:max-w-xs">
              {INCLUSION_RULES.map(value => (
                <option key={value} value={value}>{t(`github.rules.${value}`, { defaultValue: value })}</option>
              ))}
            </select>
          </label>
          {bind.isError && (
            <div role="alert" className="alert-error items-center text-base">
              <span className="min-w-0 flex-1">{errorMessage}</span>
              <button type="button" onClick={submit} className="btn-tool">{t('common.retry')}</button>
            </div>
          )}
          <div className="border-t border-surface-700 pt-3">
            <button type="submit" disabled={bind.isPending || !owner.trim() || !repo.trim() || !secret.trim()} className="btn-primary btn-sm">
              {bind.isPending ? <Spinner size={13} /> : <Plug size={13} aria-hidden="true" />}
              {bind.isPending ? t('github.binding', { defaultValue: 'Connecting…' }) : t('github.bind', { defaultValue: 'Connect' })}
            </button>
          </div>
        </form>
        {bound && <WebhookInstructions binding={bound.binding} secret={bound.secret} />}
      </div>
    </Panel>
  )
}

function WebhookInstructions({ binding, secret }: { binding: GitHubBinding; secret: string }) {
  const { t } = useTranslation()
  const { data: capabilities } = useCapabilities()
  // PUBLIC_API_URL is where GitHub reaches the backend; without it, the
  // address this browser uses, which GitHub may not be able to reach.
  const publicUrl = capabilities?.public_api_url
  const payloadUrl = `${publicUrl || API_BASE}${WEBHOOK_PATH}`
  const settingsUrl = `https://github.com/${encodeURIComponent(binding.owner)}/${encodeURIComponent(binding.repo)}/settings/hooks/new`
  return (
    <div role="status" className="space-y-2 rounded-md border border-success/40 bg-success-subtle p-3 text-base">
      <p className="flex items-center gap-1.5 font-medium text-success">
        <CircleCheck size={14} aria-hidden="true" className="flex-shrink-0" />
        {t('github.bound', { repo: `${binding.owner}/${binding.repo}`, defaultValue: '{{repo}} is connected. Now add the webhook in GitHub:' })}
      </p>
      <ol className="list-decimal space-y-1 pl-5 text-fg">
        <li>
          <a href={settingsUrl} target="_blank" rel="noreferrer" className="text-accent underline">
            {t('github.stepOpen', { defaultValue: 'Open the repository webhook settings' })}
          </a>
        </li>
        <li>{t('github.stepUrl', { defaultValue: 'Payload URL:' })} <CopyValue value={payloadUrl} /></li>
        <li>{t('github.stepType', { defaultValue: 'Content type: application/json' })}</li>
        <li>{t('github.stepSecret', { defaultValue: 'Secret (shown only now):' })} <CopyValue value={secret} /></li>
        <li>{t('github.stepEvents', { defaultValue: 'Events: "Pull requests", "Check suites" and "Statuses".' })}</li>
      </ol>
      {!publicUrl && (
        <p className="text-xs text-fg-muted">
          {t('github.publicUrlHint', { defaultValue: 'GitHub must be able to reach this URL. Set PUBLIC_API_URL in the backend to the public address (or a tunnel) and it will be used here.' })}
        </p>
      )}
    </div>
  )
}

function CopyValue({ value }: { value: string }) {
  const { t } = useTranslation()
  const [copied, setCopied] = useState<boolean | null>(null)
  const label = copied === true ? t('glassroom.copied') : copied === false ? t('common.copyFailed') : t('glassroom.copy')
  return (
    <span className="inline-flex max-w-full items-center gap-1 align-middle">
      <code className="break-all rounded bg-surface-950/60 px-1.5 py-0.5 font-mono text-xs text-fg">{value}</code>
      <button type="button" className="btn-ghost btn-icon p-1.5"
        title={label}
        aria-label={label}
        onClick={() => { void copyText(value).then(setCopied) }}>
        <Copy size={12} aria-hidden="true" />
      </button>
    </span>
  )
}

function BackfillForm({ companyId }: { companyId: number }) {
  const { t } = useTranslation()
  const { data: capabilities } = useCapabilities()
  const backfill = useBackfillGitHub()
  const [owner, setOwner] = useState('')
  const [repo, setRepo] = useState('')
  const [since, setSince] = useState('')

  function submit() {
    if (!owner.trim() || !repo.trim()) return
    backfill.mutate({
      company_id: companyId,
      owner: owner.trim(),
      repo: repo.trim(),
      ...(since ? { since: new Date(`${since}T00:00:00Z`).toISOString() } : {}),
    })
  }

  const result = backfill.data
  const refusal = backfill.error instanceof ApiError ? (backfill.error.data as { code?: string } | undefined)?.code : undefined
  const errorMessage = backfill.error instanceof ApiError && backfill.error.status === 404
    ? t('github.notBound', { defaultValue: 'Connect that repository first.' })
    : refusal === 'github_not_readable' ? t('github.notReadable')
    : refusal === 'forge_disabled' ? t('github.forgeDisabled')
    : refusal === 'github_token_refused' ? t('github.tokenRefused')
    : t('github.backfillError', { message: errorDetail(backfill.error), defaultValue: 'The import failed: {{message}}' })

  return (
    <Panel title={t('github.backfillTitle', { defaultValue: 'Import past pull requests' })}>
      <div className="space-y-3 p-3">
        {capabilities?.github && <p className="text-xs text-fg-muted">{t('github.tokenScope')}</p>}
        {capabilities && !capabilities.github && (
          <p className="flex items-start gap-1.5 text-xs text-warning">
            <TriangleAlert size={13} aria-hidden="true" className="mt-px flex-shrink-0" />
            {t('github.noToken', { defaultValue: 'The backend has no GITHUB_TOKEN: only public repositories can be imported, with a low rate limit.' })}
          </p>
        )}
        <form onSubmit={e => { e.preventDefault(); submit() }} className="space-y-3">
          <RepoFields owner={owner} repo={repo} onOwner={setOwner} onRepo={setRepo} />
          <label className="block">
            <span className="input-label">{t('github.since', { defaultValue: 'Updated since (optional)' })}</span>
            <DateInput className="w-40" value={since} onChange={setSince} />
          </label>
          {backfill.isError && (
            <div role="alert" className="alert-error items-center text-base">
              <span className="min-w-0 flex-1">{errorMessage}</span>
              <button type="button" onClick={submit} className="btn-tool">{t('common.retry')}</button>
            </div>
          )}
          <div className="border-t border-surface-700 pt-3">
            <button type="submit" disabled={backfill.isPending || !owner.trim() || !repo.trim()} className="btn-tool border border-surface-700">
              {backfill.isPending ? <Spinner size={13} /> : <Download size={13} aria-hidden="true" />}
              {backfill.isPending ? t('github.importing', { defaultValue: 'Importing…' }) : t('github.import', { defaultValue: 'Import' })}
            </button>
          </div>
        </form>
        {result && (
          <div role="status" className="space-y-1 rounded-md border border-surface-700 bg-surface-950/40 p-3 text-base text-fg">
            <p>{t('github.imported', { ingested: result.ingested, skipped: result.skipped, defaultValue: '{{ingested}} recorded, {{skipped}} already recorded or excluded.' })}</p>
            {result.errors.length > 0 && (
              <ul className="list-disc pl-5 text-xs text-danger">
                {result.errors.map(error => (
                  <li key={`${error.number}-${error.error}`}>
                    {t('github.importErrorItem', { number: error.number ?? '?', error: error.error, defaultValue: '#{{number}}: {{error}}' })}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </Panel>
  )
}

function RepoFields({ owner, repo, onOwner, onRepo }: {
  owner: string
  repo: string
  onOwner: (value: string) => void
  onRepo: (value: string) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="block">
        <span className="input-label">{t('github.owner', { defaultValue: 'Owner (user or organization)' })}</span>
        <input value={owner} onChange={e => onOwner(e.target.value)} required className="input w-full"
          placeholder={t('github.ownerPlaceholder', { defaultValue: 'my-org' })} />
      </label>
      <label className="block">
        <span className="input-label">{t('github.repo', { defaultValue: 'Repository' })}</span>
        <input value={repo} onChange={e => onRepo(e.target.value)} required className="input w-full"
          placeholder={t('github.repoPlaceholder', { defaultValue: 'my-app' })} />
      </label>
    </div>
  )
}

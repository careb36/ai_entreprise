import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ChevronDown, ChevronRight, CirclePower, Copy, FilePen, Info, Plus, ShieldCheck, X } from 'lucide-react'
import { useCurrentRole } from '../hooks/useQueries'
import { errorDetail } from '../services/api'
import {
  useCompanyWorkflows, useValidateWorkflow, useWorkflowAction, useWorkflowVersion,
  type BuiltinWorkflow, type WorkflowGraph, type WorkflowVersion,
} from '../services/workflows'
import { Badge, Button, CountPill, LoadError, LoadingLine, PageHeader, Panel } from '../components/ui'
import { useAppStore } from '../store/useAppStore'
import { WorkflowEditor, type Editing } from './workflows/WorkflowEditor'
import { ActionError, GraphSteps, StatusOf, ValidationReading, ValidityOf, WorkflowMeasurement, WorkflowProposal } from './workflows/WorkflowParts'
import { WorkflowBindings } from './workflows/WorkflowBindings'

const NEW_TEMPLATE = {
  name: 'acme.lean',
  lifecycle: 'work',
  steps: [
    { key: 'produce', type: 'produce', after: [] },
    { key: 'verify', type: 'verify', after: ['produce'] },
    { key: 'qa', type: 'review', after: ['verify'], config: { role: 'QA' } },
  ],
}

/** A definition as the editor shows it, without the version the backend sets. */
function editable(graph: WorkflowGraph, name?: string): string {
  const { version: _version, ...rest } = graph
  return JSON.stringify(name ? { ...rest, name } : rest, null, 2)
}

/**
 * The company's workflows (docs/WORKFLOWS.md §5, §6, slice 2; issue #829).
 * A Manager drafts and validates; only a signed-in Owner activates,
 * deactivates or rejects, and the backend refuses everyone else. Every
 * reading (valid, refused, the sha256) is the server's. Since slice 5 an
 * Owner binds a work workflow to a To do column, for a task kind or any;
 * an unbound active version replaces the built-in of its kind.
 */
export default function Workflows() {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  const role = useCurrentRole()
  const canDraft = role === 'Owner' || role === 'Manager'
  const query = useCompanyWorkflows(companyId)
  const [editing, setEditing] = useState<Editing | null>(null)
  const versions = query.data?.versions ?? []
  const names = [...new Set(versions.map(v => v.name))]

  return (
    <div className="page-container-reading space-y-4">
      <PageHeader title={t('workflows.title')} subtitle={t('workflows.subtitle')}
        actions={canDraft && editing === null && (
          <Button variant="primary" size="sm" icon={Plus}
            onClick={() => setEditing({ mode: 'new', text: JSON.stringify(NEW_TEMPLATE, null, 2) })}>
            {t('workflows.new')}
          </Button>
        )} />

      {query.isLoading ? (
        <LoadingLine>{t('workflows.loading')}</LoadingLine>
      ) : query.isError ? (
        <LoadError onRetry={() => query.refetch()}>{t('workflows.loadError', { message: errorDetail(query.error) })}</LoadError>
      ) : query.data && (
        <>
          {!query.data.bindings_read && (
            <p role="note" className="flex max-w-prose items-start gap-1.5 text-sm text-fg-muted">
              <Info size={14} aria-hidden="true" className="mt-0.5 flex-shrink-0 text-info" />{t('workflows.notBound')}
            </p>
          )}
          {companyId !== null && query.data.bindings && (
            <WorkflowBindings companyId={companyId} bindings={query.data.bindings} versions={versions} owner={role === 'Owner'} />
          )}
          {editing && companyId !== null && (
            <WorkflowEditor key={editing.mode === 'new' ? 'new' : editing.id} companyId={companyId} editing={editing}
              onDone={() => setEditing(null)} />
          )}
          <Panel title={t('workflows.companyVersions')}
            count={<CountPill count={versions.length} label={t('workflows.countLabel', { count: versions.length })} />}>
            {names.length === 0
              ? <p className="px-3 py-2.5 text-sm text-fg-muted">{t('workflows.none')}</p>
              : (
                <ul className="data-list">
                  {names.map(name => versions.filter(v => v.name === name).map(version => (
                    <VersionRow key={version.id} version={version} role={role} latest={version === versions.find(v => v.name === name)}
                      onRevise={graph => setEditing({ mode: 'revise', id: version.id, name, version: version.version, text: editable(graph) })} />
                  )))}
                </ul>
              )}
          </Panel>
          <Panel title={t('workflows.builtins')}>
            <p className="max-w-prose px-3 pt-2 text-xs text-fg-muted">{t('workflows.builtinsHelp')}</p>
            <ul className="data-list">
              {query.data.builtins.map(builtin => (
                <BuiltinRow key={builtin.name} builtin={builtin} canDraft={canDraft}
                  onCopy={() => setEditing({ mode: 'new', text: editable(builtin.graph, `acme.${builtin.name.split('.').pop()}`) })} />
              ))}
            </ul>
          </Panel>
        </>
      )}
    </div>
  )
}

function Sha({ sha }: { sha: string }) {
  const { t } = useTranslation()
  return <code className="font-mono text-fg-muted" title={sha}>{t('workflow.sha', { sha: sha.slice(0, 12) })}</code>
}

function VersionRow({ version, role, latest, onRevise }: {
  version: WorkflowVersion
  role: string | null
  latest: boolean
  onRevise: (graph: WorkflowGraph) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const detail = useWorkflowVersion(open ? version.id : null)
  const validate = useValidateWorkflow()
  const action = useWorkflowAction(version.company_id)
  const canDraft = role === 'Owner' || role === 'Manager'
  const owner = role === 'Owner'
  const regionId = `workflow-version-${version.id}`
  const busy = action.isPending

  return (
    <li className="data-row space-y-2 px-3 py-2.5 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className="btn-tool" aria-expanded={open} aria-controls={regionId} onClick={() => setOpen(v => !v)}>
          {open ? <ChevronDown size={13} aria-hidden="true" /> : <ChevronRight size={13} aria-hidden="true" />}
          <span className="font-mono">{version.name}</span>
        </button>
        <span className="text-xs text-fg-muted">{t('workflow.version', { version: version.version })}</span>
        <Badge tone="neutral">{t(`workflows.lifecycle.${version.lifecycle}`, { defaultValue: version.lifecycle })}</Badge>
        <StatusOf status={version.status} />
        <ValidityOf valid={version.valid} />
        <span className="text-xs"><Sha sha={version.graph_sha256} /></span>
      </div>
      <p className="text-xs text-fg-muted">
        {t('workflows.draftedBy', { who: version.created_by })}
        {version.activated_by && <>{' · '}{t('workflows.activatedBy', { who: version.activated_by })}</>}
        {version.deactivated_by && <>{' · '}{t('workflows.endedBy', { who: version.deactivated_by })}</>}
      </p>
      <WorkflowProposal version={version} />
      <WorkflowMeasurement version={version} />
      <div className="flex flex-wrap gap-2">
        {canDraft && (
          <Button size="sm" icon={ShieldCheck} loading={validate.isPending} onClick={() => validate.mutate(version.id)}>
            {t('workflows.validate')}
          </Button>
        )}
        {canDraft && latest && (
          <Button size="sm" icon={FilePen} disabled={!detail.data?.graph}
            onClick={() => detail.data?.graph && onRevise(detail.data.graph)}
            title={detail.data?.graph ? undefined : t('workflows.openToRevise')}>
            {t('workflows.revise')}
          </Button>
        )}
        {owner && version.can_activate && (
          <Button size="sm" variant="primary" icon={CirclePower} loading={busy}
            onClick={() => action.mutate({ kind: 'activate', id: version.id })}>{t('workflows.activate')}</Button>
        )}
        {owner && version.status === 'active' && (
          <Button size="sm" icon={CirclePower} loading={busy}
            onClick={() => action.mutate({ kind: 'deactivate', id: version.id })}>{t('workflows.deactivate')}</Button>
        )}
        {owner && version.status === 'draft' && (
          <Button size="sm" icon={X} loading={busy}
            onClick={() => action.mutate({ kind: 'reject', id: version.id })}>{t('workflows.reject')}</Button>
        )}
      </div>
      {!owner && version.can_activate && <p className="text-xs text-fg-muted">{t('workflows.ownerActivates')}</p>}
      {action.isError && <ActionError error={action.error} />}
      {validate.isError && <ActionError error={validate.error} />}
      {validate.data && <ValidationReading reading={validate.data} />}
      <div id={regionId} hidden={!open}>
        {open && (detail.isLoading ? <LoadingLine>{t('workflows.loadingVersion')}</LoadingLine>
          : detail.isError ? <LoadError onRetry={() => detail.refetch()}>{t('workflows.loadError', { message: errorDetail(detail.error) })}</LoadError>
            : detail.data?.graph && (
              <div className="space-y-2 rounded-md border border-border">
                {detail.data.validation && <div className="px-3 pt-2"><ValidationReading reading={detail.data.validation} /></div>}
                <GraphSteps graph={detail.data.graph} />
              </div>
            ))}
      </div>
    </li>
  )
}

function BuiltinRow({ builtin, canDraft, onCopy }: { builtin: BuiltinWorkflow; canDraft: boolean; onCopy: () => void }) {
  const { t } = useTranslation()
  return (
    <li className="data-row space-y-2 px-3 py-2.5 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <code className="chip font-mono">{builtin.name}</code>
        <Badge tone="neutral">{t('workflow.builtin')}</Badge>
        <Badge tone="neutral">{t(`workflows.lifecycle.${builtin.lifecycle}`, { defaultValue: builtin.lifecycle })}</Badge>
        {builtin.kind && <span className="text-xs text-fg-muted">{t('workflows.forKind', { kind: builtin.kind })}</span>}
        <span className="text-xs"><Sha sha={builtin.graph_sha256} /></span>
        {canDraft && (
          <span className="ml-auto"><Button size="sm" icon={Copy} onClick={onCopy}>{t('workflows.startFrom')}</Button></span>
        )}
      </div>
      <div className="rounded-md border border-border"><GraphSteps graph={builtin.graph} /></div>
    </li>
  )
}

import type { ModelCatalogEntry } from '../../services/api'
import type { Translate } from '../../i18n/translate'
import { parseTimestamp } from '../../lib/kanban'

export const COMMON_ROLES = [
  // Product & Design
  'PO', 'Designer', 'UXResearcher',
  // Engineering
  'Architect', 'Developer', 'BackendDeveloper', 'FrontendDeveloper', 'FullstackDev', 'MobileDev',
  'DataEngineer', 'MLEngineer',
  // Quality & Delivery
  'QA', 'ScrumMaster', 'DevOps', 'SecOps',
  // Support
  'TechWriter', 'Support',
]
export const SENIORITIES = ['Junior', 'Mid', 'Senior', 'Staff']

// Relative ordering used when grouping agents by role on screen.
const ROLE_DISPLAY_ORDER = [
  'PO',
  'Architect',
  'ScrumMaster',
  'Developer', 'BackendDeveloper', 'FrontendDeveloper', 'BackendDev', 'FrontendDev', 'FullstackDev', 'MobileDev',
  'DataEngineer', 'MLEngineer',
  'Designer', 'UXResearcher',
  'QA',
  'DevOps', 'SecOps', 'Security',
  'TechWriter', 'Support',
]

/**
 * A model tier is a fact about the model, not a status: every tier reads the
 * same neutral lozenge, so "fast" never borrows the warning amber.
 */
export function tierClass(_tier?: string): string {
  return 'border border-border bg-neutral-subtle text-fg-muted'
}

export function groupedTiers(models: ModelCatalogEntry[]): string[] {
  return [...new Set(models.map(model => model.tier))]
}

export function formatRelativeTime(iso: string | null, t: Translate): string {
  // The backend writes UTC without a zone: read as local time it would be hours off.
  const then = parseTimestamp(iso)
  if (then === null) return t('agentsConfig.never')
  const diffMs = Date.now() - then
  if (diffMs < 60_000) return t('agentsConfig.timeJustNow')
  if (diffMs < 3_600_000) return t('agentsConfig.timeMinutesAgo', { n: Math.floor(diffMs / 60_000) })
  if (diffMs < 86_400_000) return t('agentsConfig.timeHoursAgo', { n: Math.floor(diffMs / 3_600_000) })
  if (diffMs < 30 * 86_400_000) return t('agentsConfig.timeDaysAgo', { n: Math.floor(diffMs / 86_400_000) })
  return new Date(then).toLocaleDateString()
}

export function formatCost(usd: number | null | undefined): string {
  if (usd === null || usd === undefined) return '—'
  if (usd === 0) return '$0'
  if (usd < 0.01) return '<$0.01'
  return `$${usd.toFixed(2)}`
}

// Stable role ordering: known roles in canonical order, then alphabetical for the rest.
export function sortRoles(roles: string[]): string[] {
  const ordered = ROLE_DISPLAY_ORDER.filter(r => roles.includes(r))
  const remaining = roles.filter(r => !ROLE_DISPLAY_ORDER.includes(r)).sort()
  return [...ordered, ...remaining]
}

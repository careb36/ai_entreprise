import { useTranslation } from 'react-i18next'
import type { LucideIcon } from 'lucide-react'
import {
  Anchor, BarChart3, Bell, BookOpen, Bot, ClipboardCheck, Code2, Database, FileText, Fingerprint, Flag,
  Gauge, KeyRound, LayoutDashboard, Library, LifeBuoy, ListChecks, Mail, PieChart, Plus, Repeat, ScrollText,
  ShieldCheck, UserRound, Users, UsersRound, Workflow, Wrench, ArrowLeftRight,
} from 'lucide-react'
import { useAuthStore } from '../../store/useAuthStore'
import { useCapabilities, useCurrentRole } from '../../hooks/useQueries'
import { useSettingsSections } from './settingsSections'

/** A count shown beside a destination: what waits in Review, unread notifications. */
export type NavBadge = 'review' | 'notifications'

export interface NavItem {
  to: string
  label: string
  icon: LucideIcon
  /** Other path prefixes that belong to this destination (`/lineage` under Evidence). */
  match?: string[]
  badge?: NavBadge
}

export interface NavGroup {
  id: 'work' | 'plan' | 'insight' | 'company' | 'settings'
  label: string
  items: NavItem[]
}

/**
 * Every destination of the app as data (docs/contexts/frontend.md, App shell):
 * the sidebar's groups, the personal pages of the user and company menus, and
 * `palette`: the same groups with every page of the Settings area
 * (`settingsSections.ts`) instead of its group entries. Items a role or the
 * backend's capabilities do not allow are left out of all three.
 */
export function useShellDestinations(): { groups: NavGroup[]; personal: NavItem[]; palette: NavGroup[] } {
  const { t } = useTranslation()
  const role = useCurrentRole()
  const user = useAuthStore(state => state.user)
  const memberships = useAuthStore(state => state.memberships)
  const canCreateCompany = useAuthStore(state => state.canCreateCompany)
  const capabilities = useCapabilities()
  const canManage = role === 'Owner' || role === 'Manager'
  const owner = role === 'Owner'
  const capable = (name: 'agent_graph' | 'memory') =>
    !capabilities.isPending && !capabilities.isError && capabilities.data?.[name] === true
  const when = <T,>(condition: boolean, item: T): T[] => condition ? [item] : []
  const nav = (key: string, fallback: string) => t(`nav.${key}`, { defaultValue: fallback })

  const settings = useSettingsSections()
  const dangerPaths = settings.filter(group => group.id === 'danger').flatMap(group => group.items.map(item => item.to))
  const settingsEntries: NavItem[] = settings.filter(group => group.id !== 'danger').map(group => ({
    to: group.items[0].to,
    label: group.label,
    icon: group.items[0].icon,
    // The danger zone and /settings itself belong to the company group.
    match: [...group.items.slice(1).map(item => item.to), ...(group.id === 'company' ? ['/settings', ...dangerPaths] : [])],
  }))
  const groups: NavGroup[] = [
    { id: 'work', label: t('nav.group.work'), items: [
      { to: '/governance', label: nav('review', 'Review'), icon: ShieldCheck, badge: 'review' },
      { to: '/sprints', label: nav('sprints', 'Sprints'), icon: LayoutDashboard, match: ['/task', '/dashboard', '/analytics'] },
      { to: '/evidence', label: nav('evidence', 'Evidence'), icon: ClipboardCheck, match: ['/lineage'] },
      { to: '/notifications', label: t('nav.inbox'), icon: Bell, badge: 'notifications' },
      ...when(capable('agent_graph'), { to: '/generate', label: nav('generate', 'Generate'), icon: Code2 }),
      ...when(capable('memory'), { to: '/memory', label: nav('memory', 'Memory'), icon: Database }),
    ] },
    { id: 'plan', label: t('nav.group.plan'), items: [
      { to: '/company/specifications', label: nav('specifications', 'Specifications'), icon: FileText },
      { to: '/company/documentation', label: nav('documentation', 'Documentation'), icon: BookOpen },
      { to: '/company/wiki', label: nav('wiki', 'Wiki'), icon: Library },
      { to: '/company/procedures', label: nav('procedures', 'Procedures'), icon: ListChecks },
      { to: '/company/workflows', label: nav('workflows', 'Workflows'), icon: Workflow },
      { to: '/company/routines', label: nav('routines', 'Routines'), icon: Repeat },
    ] },
    { id: 'insight', label: t('nav.group.insight'), items: [
      { to: '/company/findings', label: nav('findings', 'Findings'), icon: Flag },
      ...when(canManage, { to: '/company/usage', label: nav('usage', 'Usage'), icon: BarChart3 }),
      { to: '/company/quotas', label: nav('quotas', 'Quotas'), icon: PieChart },
      { to: '/bench', label: nav('bench', 'Bench'), icon: Gauge },
      { to: '/company/audit-trail', label: nav('auditTrail', 'Audit trail'), icon: ScrollText },
      ...when(canManage, { to: '/company/audit-anchors', label: nav('auditAnchors', 'Audit anchors'), icon: Anchor }),
    ] },
    { id: 'company', label: t('nav.group.company'), items: [
      { to: '/agents', label: nav('agents', 'Agents'), icon: Bot },
      ...when(canManage, { to: '/company/members', label: nav('members', 'Members'), icon: Users }),
      ...when(owner, { to: '/company/teams', label: nav('teams', 'Teams'), icon: UsersRound }),
      ...when(owner, { to: '/company/duties', label: nav('duties', 'Duties and access'), icon: KeyRound }),
      ...when(owner, { to: '/company/owner-actions', label: nav('ownerActions', 'Owner actions'), icon: Wrench }),
      ...when(owner, { to: '/company/sso', label: nav('sso', 'Single sign-on'), icon: Fingerprint }),
      ...when(Boolean(user?.support_admin), { to: '/support', label: nav('helpDesk', 'Help desk'), icon: LifeBuoy }),
    ] },
    // One entry per group of the Settings area; each opens the group's first
    // page and stays current on all of them. The palette lists every page.
    { id: 'settings', label: t('nav.group.settings'), items: settingsEntries },
  ]
  const personal: NavItem[] = [
    { to: '/account', label: nav('account', 'Account'), icon: UserRound },
    { to: '/invitations', label: nav('invitations', 'Invitations'), icon: Mail },
    ...when(memberships.length > 1, { to: '/companies/select', label: t('auth.switchCompany', { defaultValue: 'Switch company' }), icon: ArrowLeftRight }),
    ...when(canCreateCompany, { to: '/companies/new', label: nav('newCompany', 'New company'), icon: Plus }),
  ]
  // The palette offers every settings page by name, not only the groups.
  const palette: NavGroup[] = groups.map(group => group.id === 'settings'
    ? { ...group, items: settings.flatMap(g => g.items.map(({ to, label, icon }) => ({ to, label, icon }))) }
    : group)
  return { groups, personal, palette }
}

function normalise(pathname: string): string {
  const path = pathname.toLowerCase().replace(/\/+$/, '')
  return path || '/'
}

/**
 * The destination a path belongs to: the item whose path (or one of its
 * `match` prefixes) is the longest prefix of it, or null. Exactly one sidebar
 * link carries `aria-current="page"`, the one this returns.
 */
export function activeItem<T extends Pick<NavItem, 'to' | 'match'>>(pathname: string, items: T[]): T | null {
  const path = normalise(pathname)
  let best: T | null = null
  let bestLength = 0
  for (const item of items) {
    for (const prefix of [item.to, ...(item.match ?? [])]) {
      const under = path === prefix || path.startsWith(`${prefix}/`)
      if (under && prefix.length > bestLength) {
        best = item
        bestLength = prefix.length
      }
    }
  }
  return best
}

import { useTranslation } from 'react-i18next'
import type { LucideIcon } from 'lucide-react'
import {
  Anchor, BarChart3, Bell, BookOpen, Bot, Boxes, ClipboardCheck, Code2, Cpu, Database, FileText, Fingerprint, Flag,
  FolderCog, Gauge, GitBranch, KeyRound, KeySquare, LayoutDashboard, Library, LifeBuoy, ListChecks, Mail, Megaphone,
  MessageSquare, PieChart, Plug, Plus, Repeat, ScrollText, ShieldAlert, ShieldCheck, Sparkles, Timer, UserRound, Users,
  UsersRound, Wrench, ArrowLeftRight,
} from 'lucide-react'
import { useAuthStore } from '../../store/useAuthStore'
import { useCapabilities, useCurrentRole } from '../../hooks/useQueries'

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
 * the sidebar's groups and the personal pages of the user and company menus.
 * Items a role or the backend's capabilities do not allow are left out, so the
 * sidebar and the command palette offer exactly the same pages.
 */
export function useShellDestinations(): { groups: NavGroup[]; personal: NavItem[] } {
  const { t } = useTranslation()
  const role = useCurrentRole()
  const user = useAuthStore(state => state.user)
  const memberships = useAuthStore(state => state.memberships)
  const capabilities = useCapabilities()
  const canManage = role === 'Owner' || role === 'Manager'
  const owner = role === 'Owner'
  const capable = (name: 'agent_graph' | 'memory') =>
    !capabilities.isPending && !capabilities.isError && capabilities.data?.[name] === true
  const when = <T,>(condition: boolean, item: T): T[] => condition ? [item] : []
  const nav = (key: string, fallback: string) => t(`nav.${key}`, { defaultValue: fallback })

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
    { id: 'settings', label: t('nav.group.settings'), items: [
      { to: '/company/models', label: nav('models', 'Models'), icon: Cpu },
      { to: '/company/model-catalog', label: nav('modelCatalog', 'Model catalog'), icon: Boxes },
      { to: '/company/project', label: nav('project', 'Project settings'), icon: FolderCog },
      { to: '/company/execution', label: nav('execution', 'Execution'), icon: Timer },
      { to: '/company/mcp', label: nav('mcp', 'MCP servers'), icon: Plug },
      { to: '/company/self-improvement', label: nav('selfImprovement', 'Self-improvement'), icon: Sparkles },
      { to: '/company/security-tests', label: nav('securityTests', 'Security tests'), icon: ShieldAlert },
      { to: '/company/notifications', label: t('nav.notificationChannels'), icon: Megaphone },
      { to: '/company/chat', label: nav('chatApprovals', 'Chat approvals'), icon: MessageSquare },
      ...when(canManage, { to: '/company/github', label: nav('github', 'GitHub'), icon: GitBranch }),
      { to: '/company/api-tokens', label: nav('apiTokens', 'API tokens'), icon: KeySquare },
    ] },
  ]
  const personal: NavItem[] = [
    { to: '/account', label: nav('account', 'Account'), icon: UserRound },
    { to: '/invitations', label: nav('invitations', 'Invitations'), icon: Mail },
    ...when(memberships.length > 1, { to: '/companies/select', label: t('auth.switchCompany', { defaultValue: 'Switch company' }), icon: ArrowLeftRight }),
    { to: '/companies/new', label: nav('newCompany', 'New company'), icon: Plus },
  ]
  return { groups, personal }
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

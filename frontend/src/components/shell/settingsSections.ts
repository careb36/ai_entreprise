import { useTranslation } from 'react-i18next'
import type { LucideIcon } from 'lucide-react'
import {
  Activity, Box, Boxes, Clock, Cpu, Folder, FolderCog, Gauge, GitBranch, GitPullRequest, Globe, KeySquare, Megaphone,
  MessageSquare, Plug, Route, Server, Settings2, ShieldAlert, ShieldCheck, Sparkles, SquareTerminal, SunMoon,
  TriangleAlert, Waypoints,
} from 'lucide-react'
import { useCurrentRole } from '../../hooks/useQueries'

/**
 * The groups of the Settings area's sub-navigation, in order; the danger zone
 * is last and alone. `personal` holds what each person sets for themselves
 * (the theme), every other group the company's settings.
 */
export type SettingsGroupId = 'company' | 'agents' | 'delivery' | 'integrations' | 'personal' | 'danger'

export interface SettingsSection {
  /** The path segment after `/settings/`. */
  id: string
  to: string
  label: string
  icon: LucideIcon
}

export interface SettingsGroup {
  id: SettingsGroupId
  label: string
  items: SettingsSection[]
}

/** Where every old settings route now lives (docs/contexts/frontend.md, Settings). */
export const LEGACY_SETTINGS_ROUTES: Record<string, string> = {
  '/company/models': '/settings/models',
  '/company/model-catalog': '/settings/model-catalog',
  '/company/project': '/settings/project',
  '/company/execution': '/settings/sandbox',
  '/company/mcp': '/settings/mcp',
  '/company/self-improvement': '/settings/self-improvement',
  '/company/security-tests': '/settings/security-tests',
  '/company/notifications': '/settings/notifications',
  '/company/chat': '/settings/chat',
  '/company/github': '/settings/github',
  '/company/api-tokens': '/settings/api-tokens',
}

/**
 * The Settings area's pages as data, after Vercel's and GitHub's settings:
 * one page per setting, grouped, the danger zone last. The Settings page's
 * sub-navigation, the sidebar's Settings group and the command palette all
 * read this list, so they never disagree. A page a role cannot use is left out.
 */
export function useSettingsSections(): SettingsGroup[] {
  const { t } = useTranslation()
  const role = useCurrentRole()
  const canManage = role === 'Owner' || role === 'Manager'
  const section = (id: string, label: string, icon: LucideIcon): SettingsSection => ({ id, to: `/settings/${id}`, label, icon })
  const when = (condition: boolean, item: SettingsSection): SettingsSection[] => condition ? [item] : []
  const nav = (key: string, fallback: string) => t(`nav.${key}`, { defaultValue: fallback })

  return [
    { id: 'company', label: t('settings.group.company'), items: [
      section('general', t('settings.sections.general.label'), Settings2),
      section('folder', t('settings.sections.folder.label'), Folder),
      section('project', nav('project', 'Project settings'), FolderCog),
    ] },
    { id: 'agents', label: t('settings.group.agents'), items: [
      section('providers', t('settings.sections.providers.label'), Plug),
      section('models', t('settings.sections.models.label'), Cpu),
      section('routing', t('settings.sections.routing.label'), Route),
      section('producers', t('settings.sections.producers.label'), SquareTerminal),
      section('autonomy', t('settings.sections.autonomy.label'), ShieldCheck),
      section('model-catalog', nav('modelCatalog', 'Model catalog'), Boxes),
      section('self-improvement', nav('selfImprovement', 'Self-improvement'), Sparkles),
    ] },
    { id: 'delivery', label: t('settings.group.delivery'), items: [
      section('git', t('settings.sections.git.label'), GitBranch),
      section('forge', t('settings.sections.forge.label'), Waypoints),
      section('run-window', t('settings.sections.runWindow.label'), Clock),
      section('limits', t('settings.sections.limits.label'), Gauge),
      section('sandbox', t('settings.sections.sandbox.label'), Box),
      section('research', t('settings.sections.research.label'), Globe),
      section('security-tests', nav('securityTests', 'Security tests'), ShieldAlert),
    ] },
    { id: 'integrations', label: t('settings.group.integrations'), items: [
      section('notifications', t('nav.notificationChannels'), Megaphone),
      section('chat', nav('chatApprovals', 'Chat approvals'), MessageSquare),
      ...when(canManage, section('github', nav('github', 'GitHub'), GitPullRequest)),
      section('mcp', nav('mcp', 'MCP servers'), Server),
      section('api-tokens', nav('apiTokens', 'API tokens'), KeySquare),
      section('capabilities', t('settings.sections.capabilities.label'), Activity),
    ] },
    // Every member's own, whatever their role, with or without a company.
    { id: 'personal', label: t('settings.group.personal'), items: [
      section('appearance', t('settings.sections.appearance.label'), SunMoon),
    ] },
    { id: 'danger', label: t('settings.group.danger'), items: [
      section('danger', t('settings.sections.danger.label'), TriangleAlert),
    ] },
  ]
}

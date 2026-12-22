import type { TFunction } from 'i18next'

// Static display metadata keyed by tier, for a model not in the live catalogue (loading, legacy agents).
export const DEFAULT_TIER = 'balanced'

export const TIER_META: Record<string, { color: string; icon: string; label: string }> = {
  strategic: { color: 'text-info bg-info-subtle',   icon: '🔵', label: 'Strategic' },
  balanced:  { color: 'text-info bg-info-subtle',   icon: '⚡', label: 'Balanced'  },
  code:      { color: 'text-success bg-success-subtle', icon: '🟢', label: 'Code'      },
  fast:      { color: 'text-warning bg-warning-subtle', icon: '🟡', label: 'Fast'    },
  preview:   { color: 'text-accent bg-accent-subtle', icon: '🔮', label: 'Preview' },
}

// ── Constants ────────────────────────────────────────────────────────────────

export const ROLES = [
  { value: 'PO',       label: 'Product Owner',        icon: '🎯', desc: 'Defines features and priorities' },
  { value: 'SM',       label: 'Scrum Master',          icon: '🔄', desc: 'Facilitates agile delivery' },
  { value: 'Architect',label: 'Solution Architect',    icon: '🏗️', desc: 'Designs system structure' },
  { value: 'Dev',      label: 'Developer',             icon: '💻', desc: 'Writes and reviews code' },
  { value: 'BackendDeveloper',  label: 'Backend Developer',  icon: '🧩', desc: 'Server-side logic, APIs and services' },
  { value: 'FrontendDeveloper', label: 'Frontend Developer', icon: '🖥️', desc: 'User interfaces in the browser' },
  { value: 'Designer', label: 'UX/UI Designer',        icon: '🎨', desc: 'UX flows, UI specs and accessibility' },
  { value: 'TechWriter', label: 'Technical Writer',    icon: '📝', desc: 'Project and API documentation' },
  { value: 'QA',       label: 'QA Engineer',           icon: '🧪', desc: 'Tests and validates quality' },
  { value: 'DevOps',   label: 'DevOps Engineer',       icon: '🚀', desc: 'CI/CD and infrastructure' },
  { value: 'Security', label: 'Security Engineer',     icon: '🔐', desc: 'Vulnerability and compliance' },
  { value: 'Data',     label: 'Data Engineer',         icon: '📊', desc: 'Pipelines and analytics' },
]

export const SENIORITIES = [
  { value: 'Junior', label: 'Junior',  color: 'text-fg',   desc: '0–2 yrs' },
  { value: 'Mid',    label: 'Mid',     color: 'text-info',   desc: '2–5 yrs' },
  { value: 'Senior', label: 'Senior',  color: 'text-accent',  desc: '5–10 yrs' },
  { value: 'Staff',  label: 'Staff',   color: 'text-accent', desc: '10+ yrs' },
]

export const AUTONOMY_LEVELS = [
  {
    value: 1,
    label: 'Level 1 — Copilot',
    icon: '🧑‍✈️',
    color: 'border-success/40 bg-success-subtle',
    badge: 'bg-success-subtle text-success',
    desc: 'Every task QA approves waits for a person to accept it, and sprints never start on their own.',
    features: ['A person accepts every task', 'A person starts every sprint', 'Every decision is audited'],
  },
  {
    value: 2,
    label: 'Level 2 — Exception Manager',
    icon: '⚡',
    color: 'border-accent/40 bg-accent-subtle',
    badge: 'bg-accent-subtle text-accent',
    desc: "Routine work closes on QA's approval. High-risk deliveries wait for a person.",
    features: ["Low-risk tasks close on QA's approval", 'High-risk deliveries wait for a person', 'A person starts each sprint'],
  },
  {
    value: 3,
    label: 'Level 3 — Full Autonomous',
    icon: '🤖',
    color: 'border-danger/40 bg-danger-subtle',
    badge: 'bg-danger-subtle text-danger',
    desc: 'Also opens the next sprint and adopts procedures on its own. High-risk deliveries still wait for a person.',
    features: ['Opens the next sprint when one closes', 'Adopts proposed procedures', 'High-risk deliveries wait for a person'],
  },
]

export const STEPS = ['Project', 'Company', 'Autonomy', 'Team', 'Review']

/** The role's name is the one every page shows (`teamRoles`); its description is the wizard's. */
export const localizedRoles = (t: TFunction) => ROLES.map(role => ({
  ...role,
  label: t(`teamRoles.${role.value}`, { defaultValue: role.label }),
  desc: t(`companyNew.roles.${role.value}.description`, { defaultValue: role.desc }),
}))

export const localizedSeniorities = (t: TFunction) => SENIORITIES.map(seniority => ({
  ...seniority,
  label: t(`companyNew.seniorities.${seniority.value}.label`, { defaultValue: seniority.label }),
  desc: t(`companyNew.seniorities.${seniority.value}.experience`, { defaultValue: seniority.desc }),
}))

export const localizedAutonomy = (t: TFunction) => AUTONOMY_LEVELS.map(level => ({
  ...level,
  label: t(`companyNew.autonomy.${level.value}.label`, { defaultValue: level.label }),
  desc: t(`companyNew.autonomy.${level.value}.description`, { defaultValue: level.desc }),
  features: level.features.map((feature, index) =>
    t(`companyNew.autonomy.${level.value}.feature${index + 1}`, { defaultValue: feature })),
}))

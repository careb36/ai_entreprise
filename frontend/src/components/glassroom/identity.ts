/** The task page that shows a backlog item and the deliverables agents attached to it. */
export function taskPath(sprintId: string, taskId: number) {
  return `/sprints/${sprintId}/tasks/${taskId}`
}

// ── Agent identity ────────────────────────────────────────────────────────────

export interface AgentIdentity {
  /** The catalogue role, or the party, this identity stands for: one per agent. */
  key: string
  initials: string
  bg: string
  ring: string
  label: string
  color: string
  /** A role the company hires (an agent), not the system, a gate or a person. */
  isAgent: boolean
}

type Look = Omit<AgentIdentity, 'key' | 'isAgent'>

/**
 * Every agent's avatar has the same quiet look: its initials and its name say
 * who it is, so no role borrows a status colour (red, amber, green) that the
 * page uses to say how something went.
 */
const AGENT_LOOK = { bg: 'bg-surface-hover', ring: 'ring-border-strong/40', color: 'text-fg' }
const PARTY_LOOK = { bg: 'bg-canvas', ring: 'ring-border', color: 'text-fg-muted' }

/**
 * The company's roles, by their catalogue name (`services/contracts/roles.py`).
 * Every stored spelling resolves to one of these through `ALIASES`.
 */
const ROLES: Record<string, Look> = {
  PO: { initials: 'PO', label: 'Product Owner', ...AGENT_LOOK },
  Architect: { initials: 'AR', label: 'Architect', ...AGENT_LOOK },
  ScrumMaster: { initials: 'SM', label: 'Scrum Master', ...AGENT_LOOK },
  Developer: { initials: 'DV', label: 'Developer', ...AGENT_LOOK },
  BackendDeveloper: { initials: 'BE', label: 'Backend Dev', ...AGENT_LOOK },
  FrontendDeveloper: { initials: 'FE', label: 'Frontend Dev', ...AGENT_LOOK },
  QA: { initials: 'QA', label: 'QA Engineer', ...AGENT_LOOK },
  DevOps: { initials: 'DO', label: 'DevOps', ...AGENT_LOOK },
  DataEngineer: { initials: 'DA', label: 'Data Engineer', ...AGENT_LOOK },
  SecOps: { initials: 'SO', label: 'SecOps', ...AGENT_LOOK },
  TechWriter: { initials: 'TW', label: 'Tech Writer', ...AGENT_LOOK },
  Designer: { initials: 'DS', label: 'Designer', ...AGENT_LOOK },
}

/** The stored spellings that are not catalogue names (`roles.ALIASES`), by their normalised form. */
const ALIASES: Record<string, string> = {
  dev: 'Developer', engineer: 'Developer', softwareengineer: 'Developer', fullstackdev: 'Developer',
  mobiledev: 'Developer', mlengineer: 'Developer', backend: 'BackendDeveloper', backenddev: 'BackendDeveloper',
  frontend: 'FrontendDeveloper', frontenddev: 'FrontendDeveloper', data: 'DataEngineer', sre: 'DevOps',
  uxuidesigner: 'Designer', productowner: 'PO', sm: 'ScrumMaster', security: 'SecOps', tester: 'QA',
  quality: 'QA', qualityassurance: 'QA',
}

/**
 * The parties that write in a sprint without being agents: the system, the
 * Verifier and the quality gate (the platform's checks), and a person.
 */
const PARTIES: Record<string, Look> = {
  System: { initials: '⚙', label: 'System', ...PARTY_LOOK },
  Verifier: { initials: 'VF', label: 'Verifier', ...PARTY_LOOK },
  Gate: { initials: 'QG', label: 'Quality gate', ...PARTY_LOOK },
  Person: { initials: 'P', label: 'Person', bg: 'bg-accent-subtle', ring: 'ring-accent/40', color: 'text-accent' },
}
const PARTY_ALIASES: Record<string, string> = {
  system: 'System', verifier: 'Verifier', qualitygate: 'Gate', gate: 'Gate', deliverygate: 'Gate',
  user: 'Person', person: 'Person',
}

function normalise(key: string): string {
  return key.toLowerCase().replace(/[\s\-_/]/g, '')
}

/** The catalogue role or party *key* stands for, or null for a name the factory does not know. */
export function canonicalRole(key: string | undefined | null): string | null {
  if (!key) return null
  const n = normalise(key)
  const role = Object.keys(ROLES).find(name => normalise(name) === n) ?? ALIASES[n]
  if (role) return role
  return Object.keys(PARTIES).find(name => normalise(name) === n) ?? PARTY_ALIASES[n] ?? null
}

/** Two letters for a name the factory does not know: its capitals, else its first two letters. */
function initialsOf(name: string): string {
  const capitals = name.replace(/[^A-Z]/g, '')
  return (capitals.length >= 2 ? capitals : name).slice(0, 2).toUpperCase()
}

/**
 * The identity of the author *key* (a role, a stored alias or a party). A name
 * the factory does not know is shown as itself, never as a generic "Agent".
 */
export function getAgent(key: string): AgentIdentity {
  const canonical = canonicalRole(key)
  if (canonical && ROLES[canonical]) return { key: canonical, isAgent: true, ...ROLES[canonical] }
  if (canonical && PARTIES[canonical]) return { key: canonical, isAgent: false, ...PARTIES[canonical] }
  const name = (key || '').trim() || 'System'
  return {
    key: name, isAgent: true, initials: initialsOf(name), label: name, ...AGENT_LOOK,
  }
}

/** The author of a message: its role when it names one (the agent's own name is not a role). */
export function authorKey(msg: { agent?: string; role?: string }): string {
  return msg.role || msg.agent || 'System'
}

export const FRESH_ACTIVITY_MS = 12_000

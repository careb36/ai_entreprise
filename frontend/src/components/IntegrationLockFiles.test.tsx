import { render, screen, within } from '@testing-library/react'
import i18n from 'i18next'
import { describe, expect, it } from 'vitest'
import { IntegrationLockFiles } from './IntegrationLockFiles'
import type { IntegrationHistoryEntry } from '../services/integration'

const entry = (id: number, lock_files: IntegrationHistoryEntry['lock_files']): IntegrationHistoryEntry =>
  ({ id, status: 'conflict', trigger: 'manual', commit: null, created_at: '', lock_files })

describe('lock files in conflict on the sprint integration', () => {
  it('shows what the daemon observed, and why one is left to a person', () => {
    render(<IntegrationLockFiles history={[
      entry(9, [{ branch: 'fabrique/task-2', path: 'uv.lock', state: 'person', reason: 'uv is not in the sandbox', observed: null }]),
      entry(8, [{
        branch: 'fabrique/task-1', path: 'web/package-lock.json', state: 'regenerated', reason: null,
        observed: { command: 'npm install --package-lock-only', exit_code: 0, sha256_before: 'a'.repeat(64), sha256_after: 'b'.repeat(64) },
      }]),
    ]} />)
    const [person, regenerated] = within(screen.getByRole('region', { name: i18n.t('lockFiles.title') })).getAllByRole('listitem')
    expect(within(person).getByText(i18n.t('lockFiles.state.person'))).toBeInTheDocument()
    expect(within(person).getByText('uv is not in the sandbox')).toBeInTheDocument()
    expect(within(regenerated).getByText('npm install --package-lock-only')).toBeInTheDocument()
    expect(regenerated).toHaveTextContent(i18n.t('lockFiles.exit', { code: 0 }))
    expect(regenerated).toHaveTextContent(i18n.t('lockFiles.hashes', { before: 'a'.repeat(12), after: 'b'.repeat(12) }))
  })

  it('shows nothing without a lock file in conflict', () => {
    const { container } = render(<IntegrationLockFiles history={[entry(1, [])]} />)
    expect(container).toBeEmptyDOMElement()
  })
})

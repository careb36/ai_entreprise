import { describe, expect, it } from 'vitest'
import { choiceOf, overridesFrom } from './ProjectSettings'
import { COMMAND_FIELDS, type CommandField } from '../services/projectSettings'

describe('overridesFrom', () => {
  it('keeps the autofix commands and the other stored lists when the root is edited', () => {
    const regenerate = [{ command: 'python3 scripts/protected_paths_data.py --grow-only', files: ['.github/CODEOWNERS'] }]
    const commands = Object.fromEntries(COMMAND_FIELDS.map(field => [field, choiceOf(undefined)])) as Record<CommandField, ReturnType<typeof choiceOf>>
    const out = overridesFrom(
      { autofix_commands: regenerate, every_delivery: ['python3 scripts/check_file_sizes.py'], programs: [] },
      { stack: '', port: '', probePath: '', web: '', commands },
    )
    expect(out.autofix_commands).toEqual(regenerate)
    expect(out.every_delivery).toEqual(['python3 scripts/check_file_sizes.py'])
  })
})

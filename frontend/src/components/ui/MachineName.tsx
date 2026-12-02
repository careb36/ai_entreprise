import { useTranslation } from 'react-i18next'
import { humanize } from './Badge'

/** The vocabularies a machine name comes from, each with its labels under `machineNames.<vocabulary>`. */
export type MachineVocabulary = 'check' | 'auditAction' | 'envVar' | 'claimKey'

/** A machine name (`claimed_files_present`) as a person reads it (`Claimed files present`), from the map or by rule. */
export function useMachineLabel() {
  const { t } = useTranslation()
  return (vocabulary: MachineVocabulary, name: string) =>
    t(`machineNames.${vocabulary}.${name.replace(/\./g, '_')}`, {
      defaultValue: vocabulary === 'envVar' ? humanize(name.toLowerCase()) : humanize(name.replace(/\./g, ' ')),
    })
}

/**
 * A check name, an audit action or an environment variable shown in words,
 * with the raw name beside it as a small code chip (and as its tooltip), so a
 * person reads the label and an operator still finds the exact name to search
 * for (issue #793). `inline` puts the chip after the label on one line.
 */
export function MachineName({ vocabulary, name, className = '' }: {
  vocabulary: MachineVocabulary
  name: string
  className?: string
}) {
  const label = useMachineLabel()(vocabulary, name)
  return (
    <span className={`inline-flex min-w-0 flex-wrap items-baseline gap-x-1.5 ${className}`.trim()}>
      <span>{label}</span>
      <code title={name} className="rounded bg-neutral-subtle px-1 font-mono text-xs font-normal text-fg-muted">{name}</code>
    </span>
  )
}

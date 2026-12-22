import { useTranslation } from 'react-i18next'
import { HelpCircle, ShieldCheck, UserRound } from 'lucide-react'
import type { AgentRunVerification, EvidenceOrigin } from '../../services/api'
import { Badge } from '../../components/ui'

/** Whether a caller, not the platform, sent the evidence these checks read. */
export function isSupplied(origin: EvidenceOrigin | null | undefined): boolean {
  return Boolean(origin && origin.kind !== 'platform' && origin.supplied)
}

/**
 * Who observed a verification's evidence, as the backend recorded it: the
 * platform, or the caller of the verify route, whose evidence is a claim. A
 * verification from before the origin was recorded says so; it is never shown
 * as the platform's.
 */
export function EvidenceOriginNote({ verification }: { verification: Pick<AgentRunVerification, 'evidence_origin'> }) {
  const { t } = useTranslation()
  const origin = verification.evidence_origin
  if (!origin) {
    return <Badge tone="neutral" icon={HelpCircle}>{t('evidence.origin.unknown')}</Badge>
  }
  if (origin.kind === 'platform') {
    return <Badge tone="success" icon={ShieldCheck}>{t('evidence.origin.platform')}</Badge>
  }
  const who = t(`evidence.origin.${origin.kind}`, { id: origin.id })
  return origin.supplied
    ? <Badge tone="warning" icon={UserRound}>{t('evidence.origin.supplied', { who })}</Badge>
    : <Badge tone="neutral" icon={UserRound}>{t('evidence.origin.requested', { who })}</Badge>
}

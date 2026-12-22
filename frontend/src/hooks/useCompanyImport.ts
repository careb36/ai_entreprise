import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { api } from '../services/api'
import { newIntention } from '../services/api/idempotency'

/**
 * A new company from an export file (issue #774), owned by whoever imports it.
 * Sending the same file again after a lost answer returns the one created.
 */
export function useCompanyImport() {
  const [intention] = useState(newIntention)
  return useMutation({
    mutationFn: ({ file, companyName }: { file: Record<string, unknown>; companyName?: string }) =>
      api.importCompany(file, companyName, intention.keyFor({ file, companyName })),
    onSuccess: intention.done,
  })
}

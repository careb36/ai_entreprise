/** An approval holds for the text the person read (issue #1041): when the draft is another one by then, nothing is approved and the page says what changed. */
import { useState } from 'react'
import { changedParts, isChangedSinceRead, readNow, type ChangedPart, type ReadAgain } from '../lib/sharedEdit'

export function useApprovalOfRead<D, B extends object>(toBody: (document: D) => B, readAgain: ReadAgain<D>) {
  const [changes, setChanges] = useState<ChangedPart<B>[] | null>(null)
  const [unread, setUnread] = useState(false)
  return {
    changes,
    /** Whether the notice explains *error*, or will once the draft is read; any other is still the page's to show. */
    explains: (error: unknown) => isChangedSinceRead(error) && !unread,
    /** After a refused approval of *read*: when it changed since, read the draft again. */
    refused: async (read: D, error: unknown) => {
      if (!isChangedSinceRead(error)) return
      const now = await readNow(readAgain)
      if (now) setChanges(changedParts(toBody(read), toBody(now)))
      setUnread(!now)
    },
  }
}

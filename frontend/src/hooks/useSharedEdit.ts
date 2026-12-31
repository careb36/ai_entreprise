/** The state of a form that two people may have open at once (`lib/sharedEdit.ts`): the page's side and the form's. */
import { useState } from 'react'
import { isEditedMeanwhile, mergeEdits, readNow, savedBy, type EditConflict, type Merged, type ReadAgain } from '../lib/sharedEdit'

interface Shared { edit_tag?: string; drafted_by?: string | null }

/** The page's side: the text its form was made from, and the conflict a save met. A form that is always open is given the document it *opened* with. */
export function useSharedEdit<D extends Shared, B>(toBody: (document: D) => B, readAgain: ReadAgain<D>, opened?: D) {
  const [base, setBase] = useState<{ body: B; tag?: string } | null>(() => (opened ? { body: toBody(opened), tag: opened.edit_tag } : null))
  const [conflict, setConflict] = useState<EditConflict<B> | null>(null)
  const [unread, setUnread] = useState(false)
  const madeFrom = (document: D) => ({ body: toBody(document), tag: document.edit_tag })
  return {
    initial: base?.body,
    madeFrom: base?.tag,
    conflict,
    /** Whether the conflict's notice explains *error*, or will once the draft is read; any other is still the page's to show. */
    explains: (error: unknown) => isEditedMeanwhile(error) && !unread,
    start: (document: D) => { setConflict(null); setBase(madeFrom(document)) },
    stop: () => { setConflict(null); setBase(null) },
    /** After a refused save: when someone saved the draft meanwhile, read theirs and say so. */
    refused: async (error: unknown) => {
      if (!base || !isEditedMeanwhile(error)) return
      const data = await readNow(readAgain)
      setUnread(!data)
      if (!data) return
      setConflict({ base: base.body, theirs: toBody(data), by: data.drafted_by ?? savedBy(error) })
      setBase(madeFrom(data))
    },
  }
}

export type MetConflict<B> = Omit<Merged<B>, 'body'> & { conflict: EditConflict<B>; mine: boolean }

/** The form's side: what the person writes, merged with a conflict once, when it arrives. */
export function useMergedBody<B extends object>(initial: B, conflict: EditConflict<B> | null | undefined, clean: (body: B) => B) {
  const [body, setBody] = useState<B>(initial)
  const [met, setMet] = useState<MetConflict<B> | null>(null)
  if (conflict && conflict !== met?.conflict) {
    const { body: merged, taken, both } = mergeEdits(clean(conflict.base), clean(body), clean(conflict.theirs))
    setMet({ conflict, taken, both, mine: true })
    setBody(merged)
  }
  const takeTheirs = () => {
    if (!met) return
    setBody(met.conflict.theirs)
    setMet({ ...met, mine: false })
  }
  // A form that stays open after its save has nothing left to say.
  return { body, setBody, met: conflict ? met : null, takeTheirs }
}

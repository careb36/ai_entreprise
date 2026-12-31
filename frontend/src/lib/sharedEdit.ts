/**
 * Two people with one document's form open (issue #1038). The save names the
 * text the form opened with (`made_from`); when the server says someone saved
 * another one meanwhile, nothing is replaced: the form keeps what this person
 * wrote, takes the other's changes to the parts this one left alone, and
 * names the parts both changed. A three-way merge by part (title,
 * requirements…), never inside one: a wrong automatic merge of a requirement
 * would be worse than asking.
 */
import { ApiError } from '../services/api'

/** What a later save by someone else left: the text the form was made from, theirs, and who. */
export interface EditConflict<B> {
  base: B
  theirs: B
  by: string | null
}

export interface Merged<B> {
  body: B
  /** The parts taken from the other person: this one had not changed them. */
  taken: (keyof B)[]
  /** The parts both changed, each in its own way: this person's stay. */
  both: (keyof B)[]
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

export function mergeEdits<B extends object>(base: B, mine: B, theirs: B): Merged<B> {
  const merged: Merged<B> = { body: { ...mine }, taken: [], both: [] }
  for (const part of Object.keys(theirs) as (keyof B)[]) {
    if (same(base[part], theirs[part]) || same(mine[part], theirs[part])) continue
    if (same(base[part], mine[part])) {
      merged.body[part] = theirs[part]
      merged.taken.push(part)
    } else merged.both.push(part)
  }
  return merged
}

/** One line per text of *value*, however it is nested: what a person reads of a part. */
export function textLines(value: unknown): string[] {
  if (typeof value === 'string') return value.trim() ? [value] : []
  if (typeof value === 'number') return [String(value)]
  if (Array.isArray(value)) return value.flatMap(textLines)
  return typeof value === 'object' && value !== null ? Object.values(value).flatMap(textLines) : []
}

const refusedAs = (error: unknown, code: string) => error instanceof ApiError && (error.data as { code?: unknown } | undefined)?.code === code

/** Whether a save was refused because someone saved the text while its form was open. */
export const isEditedMeanwhile = (error: unknown) => refusedAs(error, 'draft_edited_meanwhile') || refusedAs(error, 'edited_meanwhile')

/** Who the refusal says saved it. */
export const savedBy = (error: unknown): string | null => {
  const by = error instanceof ApiError ? (error.data as { by?: unknown } | undefined)?.by : null
  return typeof by === 'string' && by !== '?' ? by : null
}

/** The tag a form over what nobody has written yet opens with (`contracts/edit_tags.py`, `NOTHING`). */
export const NOTHING_YET = 'none'

/** Whether an approval was refused because the draft is not the text the person read. */
export const isChangedSinceRead = (error: unknown) => refusedAs(error, 'draft_changed_since_read')

/** A query's `refetch`. When it fails it still answers with the data it had. */
export type ReadAgain<D> = () => Promise<{ data?: D; isError?: boolean }>

/** The document as it is now, or undefined when it could not be read: never the old one as if it were new. */
export async function readNow<D>(readAgain: ReadAgain<D>): Promise<D | undefined> {
  const { data, isError } = await readAgain()
  return isError ? undefined : data
}

/** A part that says something else now: the lines that went and the ones that came; none of either when only the order moved. */
export interface ChangedPart<B> { part: keyof B; gone: string[]; came: string[] }

export function changedParts<B extends object>(before: B, now: B): ChangedPart<B>[] {
  return (Object.keys(now) as (keyof B)[]).filter(part => !same(before[part], now[part])).map(part => {
    const [old, current] = [textLines(before[part]), textLines(now[part])]
    return { part, gone: old.filter(line => !current.includes(line)), came: current.filter(line => !old.includes(line)) }
  })
}

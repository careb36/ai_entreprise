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
  if (Array.isArray(value)) return value.flatMap(textLines)
  return typeof value === 'object' && value !== null ? Object.values(value).flatMap(textLines) : []
}

/** Whether a save was refused because someone saved the draft while its form was open. */
export function isEditedMeanwhile(error: unknown): boolean {
  return error instanceof ApiError && (error.data as { code?: unknown } | undefined)?.code === 'draft_edited_meanwhile'
}

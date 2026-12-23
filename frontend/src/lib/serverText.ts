import i18n from '../i18n'
import type { CodedText } from '../services/api/messages'

/**
 * A text the backend wrote for a person (a hold's reason, a board comment, a
 * gate's message). The platform's own sentences carry a stable code beside the
 * stored English (`services/contracts/text_codes.py`), worded here in the
 * interface language. An agent's or a person's text has no code, nor has a
 * record from before codes existed: those show as stored. `message_quote` is
 * what the sentence quotes (a tool's output, an error, a brief): shown as
 * written, never reworded, unless it is itself a sentence of the platform with
 * its own code (`message_quote_code`): then that one is worded too.
 */
export type ServerText = CodedText

const PREFIX = 'serverText.'

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

/** Items as one text: whole sentences follow each other, phrases are listed. */
function joined(items: string[]): string {
  return items.filter(Boolean).reduce((text, item) => (text ? `${text}${text.endsWith('.') ? ' ' : '; '}${item}` : item), '')
}

/** A parameter as text: a nested message is worded too, with its quote in line. */
function param(value: unknown): unknown {
  if (Array.isArray(value)) return joined(value.map(item => String(param(item) ?? '')))
  if (isRecord(value)) return serverTextLine(value, typeof value.text === 'string' ? value.text : '')
  return value ?? ''
}

/** A message's parameters, its nested messages worded in the interface language; `lines` is one item per line. */
export function wordedParams(params: unknown): Record<string, unknown> {
  if (!isRecord(params)) return {}
  return Object.fromEntries(Object.entries(params).map(([name, value]) =>
    [name, name === 'lines' && Array.isArray(value) ? value.map(param).join('\n') : param(value)]))
}

/** The platform's words and what they quote; *stored* as it is when this build has no words for the code. */
export function serverText(message: ServerText, stored: string): { text: string; quote?: string } {
  const key = message.message_key
  if (typeof key !== 'string' || !key.startsWith(PREFIX)) return { text: stored }
  const params = wordedParams(message.message_params)
  if (!i18n.exists(key, params)) return { text: stored }
  const text = i18n.t(key, params).trimEnd()
  const quote = message.message_quote || undefined
  if (!quote || !message.message_quote_code) return { text, quote }
  // The quote is a sentence of the platform (a check's observation): its words follow, and what it quotes stays the quote.
  const said = serverText(message.message_quote_code, quote)
  if (said.text === quote) return { text, quote }
  return { text: `${text}${/[.:]$/.test(text) ? '' : '.'} ${said.text}`, quote: said.quote }
}

/** The same in one line, for a title or a line of plain text. */
export function serverTextLine(message: ServerText, stored: string): string {
  const { text, quote } = serverText(message, stored)
  return quote ? `${text.replace(/\.$/, '')}: ${quote}` : text
}

import { useTranslation } from 'react-i18next'
import { serverText, type ServerText as Message } from '../lib/serverText'

const whole = (quote: string) => quote

/**
 * A text the backend stored, in the interface language when it is the
 * platform's own (`lib/serverText.ts`). What it quotes (a tool's output, an
 * error, a brief) follows as written and set apart: `block` puts it on its own
 * line, else it continues the line.
 */
export function ServerText({ message, stored, block = false, cut = whole }: {
  message: Message
  stored: string
  block?: boolean
  /** Shortens a long quote (the conversation, which has a button for the rest). */
  cut?: (quote: string) => string
}) {
  const { t } = useTranslation()
  const { text, quote } = serverText(message, stored)
  if (!quote) return <>{text}</>
  return (
    <>
      <span>{text}</span>{' '}
      <span className="sr-only">{t('serverQuote')} </span>
      <q data-quote className={`font-mono text-xs before:content-none after:content-none ${block ? 'mt-1 block border-l-2 border-border-strong pl-2' : ''}`}>
        {cut(quote)}
      </q>
    </>
  )
}

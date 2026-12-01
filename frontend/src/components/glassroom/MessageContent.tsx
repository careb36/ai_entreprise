import { splitPaths } from '../../lib/shortPaths'

/** Plain text with its absolute paths shortened to their last two segments, the full path on hover. */
function withShortPaths(text: string, keyPrefix: string): Array<string | JSX.Element> {
  return splitPaths(text).map((piece, index) => piece.path
    ? <code key={`${keyPrefix}-path-${index}`} title={piece.path} className="rounded-sm bg-surface-raised px-1 font-mono text-xs text-fg">{piece.text}</code>
    : piece.text)
}

function renderInlineMarkdown(text: string): Array<string | JSX.Element> {
  const parts: Array<string | JSX.Element> = []
  const pattern = /\*\*(.+?)\*\*/g
  let lastIndex = 0
  let match: RegExpExecArray | null

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parts.push(...withShortPaths(text.slice(lastIndex, match.index), `t${lastIndex}`))
    }
    parts.push(
      <strong key={`bold-${match.index}`} className="font-semibold text-fg">
        {match[1]}
      </strong>,
    )
    lastIndex = match.index + match[0].length
  }

  if (lastIndex < text.length) {
    parts.push(...withShortPaths(text.slice(lastIndex), `t${lastIndex}`))
  }

  return parts.length > 0 ? parts : [text]
}

export function MessageContent({ text, isError }: { text: string; isError: boolean }) {
  return (
    <div className={`text-sm break-words leading-relaxed ${isError ? 'text-danger' : 'text-fg'}`}>
      {text.split('\n').map((line, index) => (
        <p key={`${index}-${line.slice(0, 12)}`} className={index === 0 ? '' : 'mt-1'}>
          {line.length > 0 ? renderInlineMarkdown(line) : <span>&nbsp;</span>}
        </p>
      ))}
    </div>
  )
}

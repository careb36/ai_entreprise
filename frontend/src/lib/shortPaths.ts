/**
 * Absolute file paths in an agent's message, shortened for reading (issue
 * #793): `/home/user/projects/acme/src/app/main.py` reads `…/app/main.py`,
 * and the full path stays available (the caller puts it in a `title`). A path
 * with fewer than four segments is short enough already and is left alone.
 */
export type TextPiece = { text: string; path?: string }

// A POSIX path of four or more segments, or a Windows drive path of three or more.
const ABSOLUTE_PATH = /(?<![\w.~/-])(?:\/(?:[\w.@+-]+\/){3,}[\w.@+-]+|[A-Za-z]:\\(?:[\w.@+ -]+\\){2,}[\w.@+-]+)/g

/** The last two segments of *path* after an ellipsis. */
export function shortPath(path: string): string {
  const separator = path.includes('\\') && !path.startsWith('/') ? '\\' : '/'
  const parts = path.split(separator).filter(Boolean)
  return parts.length <= 2 ? path : `…${separator}${parts.slice(-2).join(separator)}`
}

/** *text* cut into plain pieces and path pieces (`path` holds the full path, `text` its short form). */
export function splitPaths(text: string): TextPiece[] {
  const pieces: TextPiece[] = []
  let last = 0
  for (const match of text.matchAll(ABSOLUTE_PATH)) {
    const start = match.index ?? 0
    if (start > last) pieces.push({ text: text.slice(last, start) })
    pieces.push({ text: shortPath(match[0]), path: match[0] })
    last = start + match[0].length
  }
  if (last < text.length) pieces.push({ text: text.slice(last) })
  return pieces.length > 0 ? pieces : [{ text }]
}

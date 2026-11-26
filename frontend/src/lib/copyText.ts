/**
 * Put `text` on the clipboard and say whether it worked.
 *
 * `navigator.clipboard` exists only in a secure context (HTTPS, `localhost` or
 * `127.0.0.1`): a frontend opened by the machine's IP or hostname has none, and
 * a copy button that called it with `?.` did nothing and said nothing. The
 * fallback is the older `execCommand('copy')` on a hidden textarea, which most
 * browsers still honour from a click. A `false` answer means neither worked, so
 * the caller tells the person to copy the text by hand.
 */
export async function copyText(text: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // Refused (permission, focus): try the fallback below.
    }
  }
  return copyWithTextarea(text)
}

/** Focus and select a field by id, so the person can copy it by hand. */
export function selectField(id: string): void {
  const field = document.getElementById(id) as HTMLInputElement | HTMLTextAreaElement | null
  field?.focus()
  field?.select()
}

function copyWithTextarea(text: string): boolean {
  if (typeof document === 'undefined' || typeof document.execCommand !== 'function') return false
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', '')
  area.style.position = 'fixed'
  area.style.top = '0'
  area.style.left = '0'
  area.style.opacity = '0'
  const previous = document.activeElement as HTMLElement | null
  document.body.appendChild(area)
  area.focus()
  area.select()
  let ok = false
  try {
    ok = document.execCommand('copy')
  } catch {
    ok = false
  }
  document.body.removeChild(area)
  previous?.focus?.()
  return ok
}

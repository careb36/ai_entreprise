/**
 * WCAG 2.2 contrast over the design tokens (src/styles/tokens.css), for
 * `src/styles/tokens.contrast.test.ts`: each theme's colours read from the
 * stylesheet itself, the pairs the interface draws, and the ratio of each.
 *
 * The ratio is WCAG's (relative luminance, sRGB, (L1 + 0.05) / (L2 + 0.05)).
 * A colour with an alpha channel (the dark theme's `-subtle` backgrounds) is
 * composited over the layer it sits on before it is measured, as the browser
 * paints it.
 */

export type ThemeName = 'dark' | 'light'
export type Tokens = Record<string, string>

/** The colour variables of each theme's block, by name without `--color-`. */
export function readThemes(css: string): Record<ThemeName, Tokens> {
  const block = (selector: RegExp): Tokens => {
    const match = css.match(selector)
    if (!match) throw new Error(`No block for ${selector}`)
    const tokens: Tokens = {}
    for (const [, name, value] of match[1].matchAll(/--color-([\w-]+):\s*(#[0-9a-fA-F]{3,8})\s*;/g)) tokens[name] = value
    return tokens
  }
  return {
    dark: block(/:root,\s*\[data-theme='dark'\]\s*\{([^}]*)\}/),
    light: block(/\[data-theme='light'\]\s*\{([^}]*)\}/),
  }
}

type Rgba = [number, number, number, number]

function parse(hex: string): Rgba {
  let h = hex.replace('#', '')
  if (h.length === 3 || h.length === 4) h = h.split('').map(c => c + c).join('')
  const alpha = h.length === 8 ? parseInt(h.slice(6, 8), 16) / 255 : 1
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16), alpha]
}

/** `top` painted over an opaque `under`. */
function over(top: Rgba, under: Rgba): Rgba {
  const a = top[3]
  return [top[0] * a + under[0] * (1 - a), top[1] * a + under[1] * (1 - a), top[2] * a + under[2] * (1 - a), 1]
}

function luminance([r, g, b]: Rgba): number {
  const channel = (c: number) => {
    const s = c / 255
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
}

/**
 * The contrast of `fg` on `bg`, `bg` itself painted over `under` (by default
 * the theme's surface) when it is translucent. Names are token names.
 */
export function contrast(tokens: Tokens, fg: string, bg: string, under = 'surface'): number {
  const value = (name: string) => {
    const hex = tokens[name]
    if (!hex) throw new Error(`No token --color-${name}`)
    return parse(hex)
  }
  const base = over(value(under), [255, 255, 255, 1])
  const background = over(value(bg), base)
  const foreground = over(value(fg), background)
  const [l1, l2] = [luminance(foreground), luminance(background)].sort((x, y) => y - x)
  return (l1 + 0.05) / (l2 + 0.05)
}

/** WCAG 2.2 AA: 4.5:1 for text (1.4.3); 3:1 for a control's edge, the focus ring and a chart's marks (1.4.11). */
export const TEXT = 4.5
export const NON_TEXT = 3

export interface Pair {
  fg: string
  bg: string
  /** The layer a translucent `bg` sits on; the surface when absent. */
  under?: string
  min: number
  /** What the pair is, for a failure's message and the docs table. */
  use: string
}

const LAYERS = ['canvas', 'canvas-subtle', 'surface', 'surface-raised', 'surface-hover']
const TONES = ['success', 'warning', 'danger', 'info', 'neutral']
const FILLS = ['accent-emphasis', 'accent-emphasis-hover', 'success-emphasis', 'warning-emphasis', 'danger-emphasis',
  'danger-emphasis-hover', 'info-emphasis', 'neutral-emphasis']

/** Every pair the interface draws from the tokens, with its floor. */
export const PAIRS: Pair[] = [
  ...['fg', 'fg-muted', 'fg-subtle'].flatMap(fg => LAYERS.map(bg => ({ fg, bg, min: TEXT, use: 'text on a layer' }))),
  ...LAYERS.map(bg => ({ fg: 'accent', bg, min: TEXT, use: 'a link on a layer' })),
  ...['canvas', 'surface', 'surface-raised'].map(under => ({ fg: 'accent', bg: 'accent-subtle', under, min: TEXT, use: 'accent text on its subtle background' })),
  { fg: 'fg', bg: 'accent-subtle', min: TEXT, use: 'a count in the sidebar' },
  ...FILLS.map(bg => ({ fg: 'fg-on-emphasis', bg, min: TEXT, use: 'text on a solid fill' })),
  // A status's text on its badge (over every layer a badge sits on), and on the page.
  ...TONES.flatMap(tone => ['canvas', 'surface', 'surface-raised'].map(under => ({
    fg: tone, bg: `${tone}-subtle`, under, min: TEXT, use: 'status text on its subtle background',
  }))),
  ...TONES.flatMap(tone => ['canvas', 'surface', 'surface-raised', 'surface-hover'].map(bg => ({ fg: tone, bg, min: TEXT, use: 'status text on a layer' }))),
  // A diff's lines and a neutral badge: plain text on a tinted background.
  ...TONES.map(tone => ({ fg: 'fg', bg: `${tone}-subtle`, min: TEXT, use: 'text on a status background' })),
  { fg: 'fg-muted', bg: 'neutral-subtle', min: TEXT, use: 'a neutral badge' },
  { fg: 'accent', bg: 'neutral-subtle', min: TEXT, use: 'an id as code on a chip' },
  // Edges and marks (1.4.11).
  ...['canvas', 'canvas-subtle', 'surface', 'surface-raised'].map(bg => ({ fg: 'border-strong', bg, min: NON_TEXT, use: 'a control’s edge' })),
  ...['canvas', 'canvas-subtle', 'surface', 'surface-raised'].map(bg => ({ fg: 'focus-ring', bg, min: NON_TEXT, use: 'the focus ring' })),
  ...['chart-1', 'chart-2'].flatMap(fg => ['canvas', 'surface'].map(bg => ({ fg, bg, min: NON_TEXT, use: 'a chart’s line or bar' }))),
]

import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { contrast, PAIRS, readThemes, type ThemeName } from '../test/contrast'

/**
 * Both themes of tokens.css meet WCAG 2.2 AA on every pair the interface
 * draws (src/test/contrast.ts): 4.5:1 for text, 3:1 for a control's edge,
 * the focus ring and a chart's marks. The values are read from the
 * stylesheet, so a token changed without its contrast fails here.
 *
 * `CONTRAST_REPORT=/tmp/contrast.md npx vitest run src/styles/tokens.contrast.test.ts`
 * writes every ratio to that file, for the table in docs/contexts/frontend.md.
 */
const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'tokens.css'), 'utf8')
const themes = readThemes(css)
const label = (fg: string, bg: string, under?: string) => `${fg} on ${bg}${under ? ` over ${under}` : ''}`

describe.each(['dark', 'light'] as ThemeName[])('the %s theme', theme => {
  const tokens = themes[theme]

  it('defines every colour role the other theme defines', () => {
    const other = themes[theme === 'dark' ? 'light' : 'dark']
    expect(Object.keys(tokens).sort()).toEqual(Object.keys(other).sort())
  })

  it.each(PAIRS.map(pair => [label(pair.fg, pair.bg, pair.under), pair] as const))('%s meets WCAG 2.2 AA', (_name, pair) => {
    const ratio = contrast(tokens, pair.fg, pair.bg, pair.under)
    expect(ratio, `${pair.use}: ${ratio.toFixed(2)}:1, floor ${pair.min}:1`).toBeGreaterThanOrEqual(pair.min)
  })
})

describe('the contrast arithmetic', () => {
  const tokens = { white: '#ffffff', black: '#000000', grey: '#767676', half: '#00000080' }

  it('gives WCAG’s ratios for known pairs', () => {
    expect(contrast(tokens, 'black', 'white', 'white')).toBeCloseTo(21, 5)
    expect(contrast(tokens, 'white', 'white', 'white')).toBeCloseTo(1, 5)
    // #767676 on white is the classic 4.54:1.
    expect(contrast(tokens, 'grey', 'white', 'white')).toBeCloseTo(4.54, 2)
  })

  it('paints a translucent background over its layer before measuring', () => {
    // #00000080 over white is #7f7f7f: 4.00:1 against white text.
    expect(contrast(tokens, 'white', 'half', 'white')).toBeCloseTo(4.0, 2)
  })

  it('reads both themes from the stylesheet', () => {
    expect(themes.dark.canvas).toMatch(/^#/)
    expect(themes.light.canvas).toMatch(/^#/)
    expect(themes.dark.canvas).not.toBe(themes.light.canvas)
  })
})

if (process.env.CONTRAST_REPORT) {
  const rows = PAIRS.map(pair => {
    const ratios = (['dark', 'light'] as ThemeName[]).map(theme => contrast(themes[theme], pair.fg, pair.bg, pair.under).toFixed(2))
    return `| ${pair.use} | \`${label(pair.fg, pair.bg, pair.under)}\` | ${ratios.join(' | ')} | ${pair.min} |`
  })
  writeFileSync(process.env.CONTRAST_REPORT, ['| Use | Pair | Dark | Light | Floor |', '|---|---|---|---|---|', ...rows, ''].join('\n'))
}

// @vitest-environment node
/**
 * The page's Content-Security-Policy (`index.html`) allows images from its own
 * origin only, so a `data:` image in the styles never loads: every select lost
 * its arrow that way. An image the styles use is a file in `public/`.
 */
import * as fs from 'fs'
import * as path from 'path'
import { describe, expect, it } from 'vitest'

const ROOT = path.resolve(__dirname, '../..')
const sheets = fs.readdirSync(__dirname).filter(name => name.endsWith('.css'))
  .map(name => ({ name, css: fs.readFileSync(path.join(__dirname, name), 'utf8') }))

describe('images in the styles', () => {
  it('are files of the app, never data: URLs', () => {
    expect(sheets.filter(({ css }) => /url\(\s*['"]?data:/i.test(css)).map(({ name }) => name)).toEqual([])
  })

  it('exist in public/', () => {
    const files = sheets.flatMap(({ css }) => [...css.matchAll(/url\(\s*['"]?(\/[^'")]+)/g)].map(match => match[1]))
    expect(files).toContain('/select-chevron-dark.svg')
    expect(files.filter(file => !fs.existsSync(path.join(ROOT, 'public', file)))).toEqual([])
  })
})

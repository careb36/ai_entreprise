import { describe, expect, it } from 'vitest'
import { shortPath, splitPaths } from './shortPaths'

describe('absolute paths in a message', () => {
  it('keeps the last two segments of a long path', () => {
    expect(shortPath('/home/user/projects/acme/src/app/main.py')).toBe('…/app/main.py')
    expect(shortPath('C:\\Users\\ana\\acme\\src\\main.py')).toBe('…\\src\\main.py')
  })

  it('cuts a message into text and paths, the full path kept', () => {
    expect(splitPaths('Wrote /tmp/work/acme/src/app.py and README.md')).toEqual([
      { text: 'Wrote ' },
      { text: '…/src/app.py', path: '/tmp/work/acme/src/app.py' },
      { text: ' and README.md' },
    ])
  })

  it('leaves short paths, relative paths and URLs alone', () => {
    for (const text of ['Edited src/app/main.py', 'See /etc/hosts', 'Open https://example.com/a/b/c/d', 'ok']) {
      expect(splitPaths(text)).toEqual([{ text }])
    }
  })
})

import { afterEach, describe, expect, it, vi } from 'vitest'
import { copyText } from './copyText'

const execCommand = document.execCommand

afterEach(() => {
  vi.unstubAllGlobals()
  document.execCommand = execCommand
})

describe('copyText', () => {
  it('uses the clipboard API when the page has one', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    await expect(copyText('fab_abc')).resolves.toBe(true)
    expect(writeText).toHaveBeenCalledWith('fab_abc')
  })

  it('falls back to execCommand when the page is not a secure context', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined })
    let copied = ''
    document.execCommand = vi.fn(() => {
      copied = (document.activeElement as HTMLTextAreaElement).value
      return true
    })
    await expect(copyText('fab_abc')).resolves.toBe(true)
    expect(copied).toBe('fab_abc')
    expect(document.querySelector('textarea')).toBeNull()
  })

  it('falls back when the clipboard API refuses', async () => {
    const writeText = vi.fn().mockRejectedValue(new Error('denied'))
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    document.execCommand = vi.fn(() => true)
    await expect(copyText('x')).resolves.toBe(true)
  })

  it('answers false when neither way works', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined })
    document.execCommand = vi.fn(() => false)
    await expect(copyText('x')).resolves.toBe(false)
  })
})

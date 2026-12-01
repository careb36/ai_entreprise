import { useRef } from 'react'
import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { useEdgeFades } from './useEdgeFades'

function Scroller() {
  const ref = useRef<HTMLDivElement>(null)
  const fades = useEdgeFades(ref)
  return (
    <>
      <div ref={ref} data-testid="area"><div /></div>
      <output>{`${fades.left ? 'left' : ''}|${fades.right ? 'right' : ''}`}</output>
    </>
  )
}

function size(el: HTMLElement, { scrollWidth, clientWidth, scrollLeft }: { scrollWidth: number; clientWidth: number; scrollLeft: number }) {
  Object.defineProperty(el, 'scrollWidth', { configurable: true, value: scrollWidth })
  Object.defineProperty(el, 'clientWidth', { configurable: true, value: clientWidth })
  el.scrollLeft = scrollLeft
}

describe('useEdgeFades', () => {
  it('shows a fade only on the side with more to scroll to', () => {
    render(<Scroller />)
    const area = screen.getByTestId('area')
    expect(screen.getByRole('status')).toHaveTextContent('|')

    size(area, { scrollWidth: 1300, clientWidth: 1000, scrollLeft: 0 })
    fireEvent.scroll(area)
    expect(screen.getByRole('status')).toHaveTextContent('|right')

    size(area, { scrollWidth: 1300, clientWidth: 1000, scrollLeft: 150 })
    fireEvent.scroll(area)
    expect(screen.getByRole('status')).toHaveTextContent('left|right')

    size(area, { scrollWidth: 1300, clientWidth: 1000, scrollLeft: 300 })
    fireEvent.scroll(area)
    expect(screen.getByRole('status')).toHaveTextContent('left|')

    // Everything fits: no fade at all.
    size(area, { scrollWidth: 1000, clientWidth: 1000, scrollLeft: 0 })
    fireEvent(window, new Event('resize'))
    expect(screen.getByRole('status')).toHaveTextContent('|')
  })
})

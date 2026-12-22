import { useEffect, useState } from 'react'

/** After how long a request still running is said to be so, not only shown by a spinner. */
export const SLOW_AFTER_MS = 15_000

/** Whether *running* has lasted long enough to say that the work goes on. */
export function useSlow(running: boolean, afterMs = SLOW_AFTER_MS): boolean {
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    if (!running) return
    const timer = setTimeout(() => setSlow(true), afterMs)
    return () => {
      clearTimeout(timer)
      setSlow(false)
    }
  }, [running, afterMs])
  return slow
}

import { useEffect, useState } from 'react'

export const LOAD_DELAY_MS = 400

/** Imitates loading the sample data with a timer. Nothing is requested over the network. */
export function useSampleLoad() {
  const [request, setRequest] = useState({ fail: false })
  const [settled, setSettled] = useState<typeof request>()

  useEffect(() => {
    const timer = setTimeout(() => setSettled(request), LOAD_DELAY_MS)
    return () => clearTimeout(timer)
  }, [request])

  const status = settled !== request ? 'loading' : request.fail ? 'error' : 'ready'
  return {
    status,
    reload: () => setRequest({ fail: false }),
    simulateError: () => setRequest({ fail: true }),
  } as const
}

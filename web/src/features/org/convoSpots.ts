import { useSyncExternalStore } from 'react'

/** Where each conversation's bubble sits: the midpoint of the line between its two roles, in flow
 *  coordinates. The line (FlowEdge) reports it; the bubble layer reads it. The bubbles live in their
 *  own layer keyed by pair (S25), so a line that React Flow redraws or re-mounts never rebuilds the
 *  bubble on it (which replayed its pop-in: "the chat bubble pulses"). */
export type Spot = { x: number; y: number }

const spots = new Map<string, Spot>()
const listeners = new Set<() => void>()
let version = 0

export function reportSpot(key: string, x: number, y: number) {
  const cur = spots.get(key)
  if (cur && Math.abs(cur.x - x) < 0.5 && Math.abs(cur.y - y) < 0.5) return
  spots.set(key, { x, y })
  version++
  for (const l of listeners) l()
}

const subscribe = (l: () => void) => {
  listeners.add(l)
  return () => listeners.delete(l)
}

/** The current spot of a pair's bubble (undefined until its line has been drawn once). */
export function useSpot(key: string): Spot | undefined {
  useSyncExternalStore(subscribe, () => version)
  return spots.get(key)
}

import type { Edge } from '@xyflow/react'

export type Pulse = { from: string; to: string; escalation: boolean; until: number }

export const MESSAGE_MS = 4000
export const ESCALATION_MS = 8000

/** Dashes flow from sender to recipient; escalations are red, labelled and flash. */
function look(p: Pulse, reverse: boolean): Partial<Edge> {
  const colour = p.escalation ? 'var(--status-blocked)' : 'var(--status-working)'
  return {
    animated: true,
    className: p.escalation ? 'edge-escalation' : 'edge-message',
    style: { stroke: colour, strokeWidth: 2, animationDirection: reverse ? 'reverse' : 'normal' },
    ...(p.escalation && {
      label: 'Escalation',
      labelStyle: { fill: 'var(--foreground)', fontWeight: 600 },
      labelBgStyle: { fill: 'var(--card)', stroke: colour },
    }),
    ariaLabel: `${p.escalation ? 'Escalation' : 'Message'} from ${p.from} to ${p.to}`,
  }
}

/** The pulse to show for one link: an escalation wins over a later ordinary message. */
const shown = (hits: Pulse[]) => hits.findLast((p) => p.escalation) ?? hits.at(-1)

const pairKey = (a: string, b: string) => [a, b].sort().join('|')

/** Reporting lines, lit up by live messages, plus a temporary edge for each message between
 *  roles that have no reporting line. */
export function messageEdges(lines: Edge[], pulses: Pulse[]): Edge[] {
  if (!pulses.length) return lines
  const byPair = new Map<string, Pulse[]>()
  for (const p of pulses) byPair.set(pairKey(p.from, p.to), [...(byPair.get(pairKey(p.from, p.to)) ?? []), p])

  const out = lines.map((e) => {
    const key = pairKey(e.source, e.target)
    const p = shown(byPair.get(key) ?? [])
    byPair.delete(key)
    return p ? { ...e, ...look(p, p.from === e.target) } : e
  })

  const known = new Set(lines.flatMap((e) => [e.source, e.target]))
  for (const hits of byPair.values()) {
    const p = shown(hits)
    if (!p || p.from === p.to || !known.has(p.from) || !known.has(p.to)) continue
    // the founder node only has a bottom handle, so its links always start there; peers arc below
    const founder = p.from === 'founder' || p.to === 'founder'
    const source = founder ? 'founder' : p.from
    const target = source === p.from ? p.to : p.from
    out.push({
      id: `msg:${p.from}->${p.to}`,
      source,
      target,
      type: 'default',
      ...(!founder && { targetHandle: 'msg-in' }),
      ...look(p, source !== p.from),
    })
  }
  return out
}

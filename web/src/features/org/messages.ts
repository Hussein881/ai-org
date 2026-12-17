import type { Edge } from '@xyflow/react'

/** `handoff`: a task created by one role for another (S24); drawn green, between message and escalation. */
export type Pulse = { from: string; to: string; escalation: boolean; until: number; handoff?: boolean }

export const MESSAGE_MS = 4000
export const ESCALATION_MS = 8000

export type FlowKind = 'message' | 'handoff' | 'escalation'
/** A conversation between two roles, shown as a chat bubble on their line (S24). */
export type Convo = { key: string; a: string; b: string; from: string; to: string; at: number; escalation: boolean }
export type ConvoView = Convo & { open: boolean; onToggle: (key: string | null) => void }
export type FlowData = { kind?: FlowKind; reverse?: boolean; shape?: 'step' | 'curve'; convo?: ConvoView }

/** A bubble stays this long after the pair's last message (an open one stays until closed). */
export const CONVO_MS = 90_000

const COLOUR: Record<FlowKind, string> = {
  message: 'var(--status-working)',
  handoff: 'var(--status-ok)',
  escalation: 'var(--status-blocked)',
}
const kindOf = (p: Pulse): FlowKind => (p.escalation ? 'escalation' : p.handoff ? 'handoff' : 'message')
const WORD: Record<FlowKind, string> = { message: 'Message', handoff: 'Task handoff', escalation: 'Escalation' }

/** Glowing dots travel from sender to recipient; escalations are red, labelled and flash. */
function look(p: Pulse, reverse: boolean): Partial<Edge> {
  const kind = kindOf(p)
  const colour = COLOUR[kind]
  return {
    animated: true,
    className: p.escalation ? 'edge-escalation' : 'edge-message',
    style: { stroke: colour, strokeWidth: 2, animationDirection: reverse ? 'reverse' : 'normal' },
    ...(p.escalation && {
      label: 'Escalation',
      labelStyle: { fill: 'var(--foreground)', fontWeight: 600 },
      labelBgStyle: { fill: 'var(--card)', stroke: colour },
    }),
    ariaLabel: `${WORD[kind]} from ${p.from} to ${p.to}`,
  }
}

/** The pulse to show for one link: an escalation wins over a later ordinary message, and a message
 *  over a handoff (create_task sends the task's message just before its task.created event). */
const shown = (hits: Pulse[]) => hits.findLast((p) => p.escalation) ?? hits.findLast((p) => !p.handoff) ?? hits.at(-1)

export const pairKey = (a: string, b: string) => [a, b].sort().join('|')

/** The one edge between two roles with no reporting line (S25): the same id and orientation for a
 *  message, its reply and the quiet curve that holds the pair's bubble afterwards, so the bubble on it
 *  is never re-mounted (it used to pop in again on every message: "the bubble pulses"). The founder
 *  node only has a bottom handle, so its links start there; peers run in name order and arc below. */
export function peerEdge(a: string, b: string): Edge {
  const founder = a === 'founder' || b === 'founder'
  const [lo, hi] = a < b ? [a, b] : [b, a]
  const [source, target] = founder ? ['founder', a === 'founder' ? b : a] : [lo, hi]
  return { id: `peer:${pairKey(a, b)}`, source, target, ...(!founder && { targetHandle: 'msg-in' }) }
}

/** Every edge is drawn by the `flow` edge; `data` says whether (and which way) it is live. */
const flow = (e: Edge, shape: FlowData['shape'], p?: Pulse, reverse = false): Edge => ({
  ...e,
  type: 'flow',
  data: { ...(e.data ?? {}), shape, ...(p && { kind: kindOf(p), reverse }) } satisfies FlowData,
})

/** Reporting lines, lit up by live messages, plus a temporary edge for each message between
 *  roles that have no reporting line. */
export function messageEdges(lines: Edge[], pulses: Pulse[], convos: ConvoView[] = []): Edge[] {
  if (!pulses.length && !convos.length) return lines
  const byPair = new Map<string, Pulse[]>()
  for (const p of pulses) byPair.set(pairKey(p.from, p.to), [...(byPair.get(pairKey(p.from, p.to)) ?? []), p])

  const out = lines.map((e) => {
    const key = pairKey(e.source, e.target)
    const p = shown(byPair.get(key) ?? [])
    byPair.delete(key)
    return p ? { ...flow(e, 'step', p, p.from === e.target), ...look(p, p.from === e.target) } : e
  })

  const known = new Set(lines.flatMap((e) => [e.source, e.target]))
  for (const hits of byPair.values()) {
    const p = shown(hits)
    if (!p || p.from === p.to || !known.has(p.from) || !known.has(p.to)) continue
    const base = peerEdge(p.from, p.to)
    out.push({ ...flow(base, 'curve', p, base.source !== p.from), ...look(p, base.source !== p.from) })
  }
  return withConvos(out, convos, known)
}

/** Hangs each conversation's bubble on the edge between its two roles; a pair with no edge left
 *  (a peer message whose pulse has ended) gets a quiet curve to hold the bubble. */
function withConvos(edges: Edge[], convos: ConvoView[], known: Set<string>): Edge[] {
  if (!convos.length) return edges
  const byPair = new Map(convos.map((c) => [c.key, c]))
  const out = edges.map((e) => {
    const c = byPair.get(pairKey(e.source, e.target))
    if (!c) return e
    byPair.delete(c.key)
    return { ...e, type: 'flow', data: { shape: 'step', ...(e.data ?? {}), convo: c } }
  })
  for (const c of byPair.values()) {
    if (!known.has(c.a) || !known.has(c.b)) continue
    out.push({ ...peerEdge(c.a, c.b), type: 'flow', data: { shape: 'curve', convo: c } satisfies FlowData })
  }
  return out
}

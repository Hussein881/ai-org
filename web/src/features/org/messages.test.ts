import { describe, expect, it } from 'vitest'
import { messageEdges, type Pulse } from './messages'

const lines = [
  { id: 'founder->ceo', source: 'founder', target: 'ceo' },
  { id: 'founder->board', source: 'founder', target: 'board' },
  { id: 'founder->qa', source: 'founder', target: 'qa' },
  { id: 'ceo->dir', source: 'ceo', target: 'dir' },
]
const pulse = (from: string, to: string, escalation = false): Pulse => ({ from, to, escalation, until: 1 })

describe('message edges', () => {
  it('leaves the chart alone when nothing is being said', () => {
    expect(messageEdges(lines, [])).toBe(lines)
  })

  it('lights the reporting line, running backwards for a message sent up it', () => {
    const [down] = messageEdges(lines, [pulse('founder', 'ceo')])
    expect(down).toMatchObject({ animated: true, style: { animationDirection: 'normal' } })
    const up = messageEdges(lines, [pulse('dir', 'ceo')])
    expect(up).toHaveLength(lines.length)
    expect(up[3]).toMatchObject({ animated: true, style: { animationDirection: 'reverse' } })
    expect(up[0]).toBe(lines[0])
  })

  it('draws a temporary edge between peers, once per pair, in the latest direction', () => {
    const out = messageEdges(lines, [pulse('ceo', 'board'), pulse('board', 'ceo')])
    expect(out).toHaveLength(lines.length + 1)
    // one edge per pair, in name order; the latest message (board -> ceo) runs against it
    expect(out.at(-1)).toMatchObject({ id: 'peer:board|ceo', source: 'board', target: 'ceo', targetHandle: 'msg-in', data: { reverse: false } })
    const back = messageEdges(lines, [pulse('board', 'ceo'), pulse('ceo', 'board')]).at(-1)
    expect(back).toMatchObject({ id: 'peer:board|ceo', source: 'board', target: 'ceo', data: { reverse: true } })
  })

  it('marks an escalation red and labelled, even if an ordinary message follows', () => {
    const out = messageEdges(lines, [pulse('qa', 'founder', true), pulse('founder', 'qa')])
    expect(out[2]).toMatchObject({ className: 'edge-escalation', label: 'Escalation', style: { stroke: 'var(--status-blocked)' } })
  })

  it('starts founder links at the founder node and ignores roles not on the chart', () => {
    const out = messageEdges(lines, [pulse('dir', 'founder'), pulse('ceo', 'nobody')])
    expect(out).toHaveLength(lines.length + 1)
    expect(out.at(-1)).toMatchObject({ source: 'founder', target: 'dir', style: { animationDirection: 'reverse' } })
    expect(out.at(-1)?.targetHandle).toBeUndefined()
  })
})

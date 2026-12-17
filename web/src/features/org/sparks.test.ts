import { describe, expect, it } from 'vitest'
import { messageEdges } from './messages'
import { handoffOf, resolveSparks, sparkOf } from './sparks'

const ev = (kind: string, actor: string, payload: Record<string, unknown> = {}, task_id: string | null = null) => ({ kind, actor, payload, task_id })

describe('activity sparks', () => {
  it('lights the role behind a model call, not the provider that is the actor', () => {
    expect(sparkOf(ev('usage.recorded', 'claude_cli', { role: 'ceo' }))).toEqual({ slug: 'ceo', label: 'model call' })
    expect(sparkOf(ev('usage.recorded', 'claude_cli', {}))).toBeNull()
  })
  it('flashes tool steps, new tasks (on the assignee) and starts; ignores going idle', () => {
    expect(sparkOf(ev('run.step', 'coding-workers', { role: 'coding-workers' }))?.label).toBe('tool step')
    expect(sparkOf(ev('task.created', 'ceo', { assignee: 'engineering-director' }))).toEqual({ slug: 'engineering-director', label: 'new task' })
    expect(sparkOf(ev('role.status', 'ceo', { slug: 'ceo', status: 'working' }))?.label).toBe('started')
    expect(sparkOf(ev('role.status', 'ceo', { slug: 'ceo', status: 'idle' }))).toBeNull()
    expect(sparkOf(ev('alert.created', 'ceo'))).toBeNull()
    // class: only role slugs are spark targets; run.finished is emitted by the echo worker
    expect(sparkOf(ev('run.finished', 'echo-worker'))).toBeNull()
    expect(sparkOf(ev('run.finished', 'echo-worker', {}, 't1'))).toEqual({ taskId: 't1', label: 'done' })
    expect(sparkOf(ev('briefing.written', 'chief-of-staff'))).toEqual({ slug: 'chief-of-staff', label: 'briefing' })
  })
  it('turns a task one role makes for another into a handoff, never a self-handoff', () => {
    expect(handoffOf(ev('task.created', 'ceo', { assignee: 'qa' }))).toEqual({ from: 'ceo', to: 'qa' })
    expect(handoffOf(ev('task.created', 'ceo', { assignee: 'ceo' }))).toBeNull()
    expect(handoffOf(ev('task.created', 'ceo', {}))).toBeNull()
    expect(handoffOf(ev('message', 'ceo', { assignee: 'qa' }))).toBeNull()
  })
  it('draws a handoff green and names it, with dots running the right way', () => {
    const lines = [{ id: 'ceo->dir', source: 'ceo', target: 'dir', type: 'flow', data: { shape: 'step' as const } }]
    const [e] = messageEdges(lines, [{ from: 'dir', to: 'ceo', escalation: false, handoff: true, until: 1 }])
    expect(e).toMatchObject({ type: 'flow', ariaLabel: 'Task handoff from dir to ceo', style: { stroke: 'var(--status-ok)' }, data: { kind: 'handoff', reverse: true, shape: 'step' } })
  })
})

describe('conversation bubbles', () => {
  const lines = [
    { id: 'founder->ceo', source: 'founder', target: 'ceo' },
    { id: 'founder->cos', source: 'founder', target: 'cos' },
  ]
  const convo = (a: string, b: string, open = false) => ({ key: [a, b].sort().join('|'), a, b, from: a, to: b, at: 0, escalation: false, open, onToggle: () => {} })

  it('hangs the bubble on the reporting line of the pair', () => {
    const out = messageEdges(lines, [], [convo('ceo', 'founder')])
    expect(out).toHaveLength(2)
    expect(out[0]).toMatchObject({ type: 'flow', data: { convo: { key: 'ceo|founder' } } })
    expect(out[1]).toBe(lines[1])
  })
  it('gives a peer pair with no line a quiet curve (no dots) to hold the bubble, once', () => {
    const out = messageEdges(lines, [{ from: 'cos', to: 'ceo', escalation: false, until: 1 }], [convo('ceo', 'cos')])
    const peer = out.filter((e) => e.id.startsWith('peer:'))
    expect(peer).toHaveLength(1)
    expect(peer[0]).toMatchObject({ targetHandle: 'msg-in', data: { kind: 'message', convo: { key: 'ceo|cos' } } })
    const quiet = messageEdges(lines, [], [convo('ceo', 'cos')]).at(-1)
    expect(quiet).toMatchObject({ id: 'peer:ceo|cos', data: { shape: 'curve' } })
    expect((quiet?.data as { kind?: string }).kind).toBeUndefined()
  })
  it('keeps the bubble on one edge (same id, ends and handle) through a message, its reply and after', () => {
    const at = (pulses: Parameters<typeof messageEdges>[1]) => {
      const e = messageEdges(lines, pulses, [convo('ceo', 'cos')]).find((x) => (x.data as { convo?: unknown } | undefined)?.convo)
      return e && { id: e.id, source: e.source, target: e.target, targetHandle: e.targetHandle }
    }
    const sent = at([{ from: 'cos', to: 'ceo', escalation: false, until: 1 }])
    expect(sent).toBeDefined()
    expect(at([{ from: 'ceo', to: 'cos', escalation: false, until: 2 }])).toEqual(sent)
    expect(at([])).toEqual(sent)
  })
  it('skips roles that are not on the chart', () => {
    expect(messageEdges(lines, [], [convo('ceo', 'ghost')])).toHaveLength(2)
  })
})

describe('message vs handoff on one link', () => {
  it('keeps the message (the request) when its task.created handoff arrives just after', () => {
    const lines = [{ id: 'dir->cw', source: 'dir', target: 'cw' }]
    const [e] = messageEdges(lines, [
      { from: 'dir', to: 'cw', escalation: false, until: 1 },
      { from: 'dir', to: 'cw', escalation: false, handoff: true, until: 2 },
    ])
    expect(e).toMatchObject({ ariaLabel: 'Message from dir to cw', data: { kind: 'message' } })
  })
})

describe('done spark', () => {
  it('lights the assignee of the finished task, never the echo worker, and drops unknown tasks', () => {
    const out = resolveSparks(
      [
        { id: 1, taskId: 't1', label: 'done', until: 1 },
        { id: 2, taskId: 'gone', label: 'done', until: 1 },
        { id: 3, slug: 'qa', label: 'model call', until: 1 },
      ],
      (id) => ({ t1: 'coding-workers' })[id],
    )
    expect(out.map((s) => [s.slug, s.label])).toEqual([['coding-workers', 'done'], ['qa', 'model call']])
  })
})

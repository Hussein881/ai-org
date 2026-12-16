import { describe as suite, expect, it } from 'vitest'
import type { Role, RoleActivity } from '@/lib/api'
import { stepText, stepsOf } from '@/lib/events'
import { metaText, elapsed, stateOf } from '@/features/org/roleState'
import { stageName, tokensText, widths } from '@/features/tasks/RunStrip'
import { buildSpan, describe, options, span } from './describe'

const role: Role = { slug: 'ceo', name: 'CEO', department: 'x', reports_to: 'founder', model: 'm', provider: 'p', status: 'idle', version: 1 }
const act = (extra: Partial<RoleActivity> = {}): RoleActivity => ({ slug: 'ceo', calls_today: 0, last_event_kind: null, last_event_at: null, state: 'idle', substeps: [], ...extra })

suite('tool steps', () => {
  it('reads like "Edit app/x.py (4.1 s, ok)"', () => {
    expect(stepText({ tool: 'Edit', target: 'app/x.py', ms: 4100, ok: true })).toBe('Edit app/x.py (4.1 s, ok)')
    expect(stepText({ tool: 'Bash', target: 'pytest -q', ms: 900, ok: false })).toBe('Bash pytest -q (0.9 s, failed)')
    expect(stepText({ tool: 'Read', ms: null, ok: true })).toBe('Read (ok)')
    expect(stepText({})).toBe('tool (ok)')
  })

  it('lists the steps of an event and ignores a malformed payload', () => {
    expect(stepsOf({ steps: [{ tool: 'Read', target: 'a.py', ms: 5, ok: true }, 3, null, { tool: 'Grep', ms: 10, ok: true }] })).toEqual(['Read a.py (0.0 s, ok)', 'Grep (0.0 s, ok)'])
    expect(stepsOf({ steps: 'nope' })).toEqual([])
    expect(stepsOf({})).toEqual([])
  })

  it('describes activity lines', () => {
    const base = { actor: 'coding-workers' }
    expect(describe({ ...base, kind: 'run.step', payload: { steps: [{ tool: 'Edit', target: 'a.py', ms: 100, ok: true }], dropped: 3 } })).toBe('Edit a.py (0.1 s, ok) (+3 more)')
    expect(describe({ ...base, kind: 'run.step', payload: {} })).toBe('used tools')
    expect(describe({ actor: 'build-runner', kind: 'build.finished', payload: { slice: 'S18', outcome: 'SLICE_DONE' } })).toBe('Build runner finished S18: SLICE_DONE')
    expect(describe({ actor: 'ceo', kind: 'run.failed', payload: {} })).toBe('ceo had a run fail')
  })

  it('builds filter options with "all" first and the rest sorted and unique', () => {
    expect(options(['b', 'a', 'b'], 'All')).toEqual([{ value: 'all', label: 'All' }, { value: 'a', label: 'a' }, { value: 'b', label: 'b' }])
  })

  it('formats spans', () => {
    expect(span(35_000)).toBe('35 s')
    expect(span(250_000)).toBe('4 m 10 s')
    expect(span(4_800_000)).toBe('1 h 20 m')
    expect(buildSpan({ started_at: '2026-12-16T01:00:00Z', finished_at: '2026-12-16T01:40:00Z' })).toBe('40 m 0 s')
  })
})

suite('role state', () => {
  const now = Date.parse('2026-12-16T12:10:10Z')
  it('working: step and elapsed time', () => {
    const a = act({ state: 'working', step: 'Edit app/x.py (4.1 s, ok)', since: '2026-12-16T12:08:00Z' })
    expect(stateOf(role, a)).toEqual({ status: 'working', label: 'Working' })
    expect(metaText(a, now)).toBe('Edit app/x.py (4.1 s, ok) · 2 m 10 s')
    expect(elapsed('2026-12-16T12:10:00Z', now)).toBe('10 s')
  })

  it('waiting says why', () => {
    for (const [why, label] of [['quota', 'Waiting: quota'], ['approval', 'Waiting: approval'], ['question', 'Waiting: question'], ['sandbox', 'Waiting: sandbox'], ['retry', 'Waiting: retry']] as const)
      expect(stateOf(role, act({ state: 'waiting', waiting: why }))).toEqual({ status: 'waiting', label })
    expect(metaText(act({ state: 'waiting', waiting: 'quota', waiting_until: '2026-12-16T14:20:00Z' }), now)).toMatch(/^until /)
    expect(metaText(act({ state: 'waiting', waiting: 'approval' }), now)).toBe('Needs a decision')
  })

  it('idle falls back to the stored role status', () => {
    expect(stateOf({ ...role, status: 'working' }, act())).toEqual({ status: 'working', label: null })
    expect(stateOf(role, undefined)).toEqual({ status: 'idle', label: null })
    expect(metaText(act(), now)).toBeNull()
  })
})

suite('run timeline', () => {
  it('names stages and tokens', () => {
    expect(stageName({ role: 'coding-workers', purpose: 'code' })).toBe('coding')
    expect(stageName({ role: 'qa', purpose: 'review' })).toBe('QA review')
    expect(stageName({ role: 'ceo', purpose: 'default' })).toBe('work')
    expect(tokensText({ input_tokens: 10, output_tokens: 5 })).toBe('10 in / 5 out')
    expect(tokensText({ input_tokens: null, output_tokens: null })).toBe('tokens not reported')
  })

  it('widths sum to 100 and keep short calls visible', () => {
    const w = widths([100_000, 10, null])
    expect(w.reduce((a, b) => a + b, 0)).toBeCloseTo(100)
    expect(Math.min(...w)).toBeGreaterThan(3)
    expect(widths([])).toEqual([])
  })
})

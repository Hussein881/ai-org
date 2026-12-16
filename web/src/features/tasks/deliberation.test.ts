import { describe, expect, it } from 'vitest'
import type { PlanBody } from '@/lib/api'
import { callLabel, planFieldChanges, reviewLine, stepDiff } from './deliberation'

const step = (key: string, over: Partial<PlanBody['tasks'][number]> = {}) => ({
  key,
  title: `Step ${key}`,
  description: `Do ${key}`,
  assignee: 'engineering-director',
  depends_on: [] as string[],
  ...over,
})
const plan = (tasks: PlanBody['tasks'], over: Partial<PlanBody> = {}): PlanBody => ({
  summary: 'Ship it',
  risk: 'low',
  change: 'minor',
  tasks,
  hard_floor: [],
  ...over,
})

describe('stepDiff', () => {
  it('marks added, removed, changed and unchanged steps by key', () => {
    const draft = plan([step('a'), step('b'), step('c')])
    const final = plan([step('a'), step('b', { assignee: 'qa', depends_on: ['a'] }), step('d')])
    const d = stepDiff(draft, final)
    expect(d.map((c) => [c.key, c.kind])).toEqual([
      ['a', 'same'],
      ['b', 'changed'],
      ['d', 'added'],
      ['c', 'removed'],
    ])
    const b = d[1]
    expect(b?.kind === 'changed' && b.fields).toEqual(['owner', 'depends on'])
  })

  it('treats the same dependencies in the same order as unchanged', () => {
    const draft = plan([step('a'), step('b', { depends_on: ['a'] })])
    expect(stepDiff(draft, plan([step('a'), step('b', { depends_on: ['a'] })])).every((c) => c.kind === 'same')).toBe(true)
  })
})

describe('planFieldChanges', () => {
  it('lists only the plan fields that differ', () => {
    expect(planFieldChanges(plan([]), plan([], { risk: 'high' }))).toEqual([{ field: 'risk', before: 'low', after: 'high' }])
    expect(planFieldChanges(plan([]), plan([]))).toEqual([])
  })
})

describe('reviewLine', () => {
  it('names Codex, the same-vendor fallback, and why a plan was not reviewed', () => {
    expect(reviewLine({ status: 'reviewed', reason: null, cos_vendor: 'codex', rounds: 1, changed: true })).toBe(
      'Reviewed by the Chief of Staff (Codex), 1 round. The plan changed.',
    )
    expect(reviewLine({ status: 'reviewed', reason: null, cos_vendor: 'same-vendor', rounds: 2, changed: false })).toMatch(/same-vendor fallback.*2 rounds.*did not change/)
    expect(reviewLine({ status: 'not_reviewed', reason: 'timeout', cos_vendor: null, rounds: 0, changed: false })).toMatch(
      /^Not reviewed by the Chief of Staff: it did not answer within 120 s/,
    )
    expect(reviewLine({ status: 'not_reviewed', reason: null, cos_vendor: null, rounds: 0, changed: false })).toMatch(/no reason recorded/)
  })
})

describe('callLabel', () => {
  it('labels known steps and passes unknown ones through', () => {
    expect(callLabel('final_retry')).toBe('CEO final (retry)')
    expect(callLabel('other')).toBe('other')
  })
})

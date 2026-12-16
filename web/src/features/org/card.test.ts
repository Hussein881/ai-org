import { describe, expect, it } from 'vitest'
import type { Role, RoleActivity, Task } from '@/lib/api'
import { cardInfo } from './OrgPage'
import { doingText } from './RoleCard'

const role: Role = { slug: 'ceo', name: 'CEO', department: 'x', reports_to: 'founder', model: 'm', provider: 'p', status: 'idle', version: 1 }
const act = (extra: Partial<RoleActivity> = {}): RoleActivity => ({ slug: 'ceo', calls_today: 3, last_event_kind: null, last_event_at: null, state: 'idle', substeps: [], ...extra })
const task = (id: string, status: string, updated_at: string): Task => ({
  id, title: `task ${id}`, description: '', assignee: 'ceo', status, status_reason: null, created_at: updated_at, updated_at,
})

describe('org card info', () => {
  it('picks the most recently updated running task per role', () => {
    const info = cardInfo([act()], [task('a', 'running', '2026-11-30T01:00:00Z'), task('b', 'verifying', '2026-11-30T02:00:00Z'), task('c', 'completed', '2026-11-30T03:00:00Z')])
    expect(info.get('ceo')?.task?.id).toBe('b')
    expect(info.get('ceo')?.activity?.calls_today).toBe(3)
  })

  it('says what the role is doing: task, else last activity, else nothing yet', () => {
    const now = Date.parse('2026-11-30T12:00:00Z')
    expect(doingText(role, { task: task('a', 'running', '2026-11-30T01:00:00Z') }, now)).toBe('task a')
    expect(doingText(role, { activity: act({ last_event_kind: 'run.finished', last_event_at: '2026-11-30T11:00:00Z' }) }, now)).toMatch(/^Last: finished a run, 1 h/)
    expect(doingText(role, { activity: act() }, now)).toBe('No activity yet')
  })
})

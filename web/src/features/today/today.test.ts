import { describe, expect, it } from 'vitest'
import type { AlertItem, OrgEvent, Task } from '@/lib/api'
import { ago } from '@/lib/time'
import { eventText } from '@/lib/events'
import { decisions, leadText, mergeEvents } from './today'

const alert = (id: string, extra: Partial<AlertItem> = {}): AlertItem => ({
  id, title: `alert ${id}`, body: '', kind: 'escalation', link: '/tasks/1', role: 'ceo', severity: 'warning',
  action_needed: true, read_at: null, delivery: {}, created_at: '2026-11-30T10:00:00Z', ...extra,
})
const task = (id: string, status: string, updated_at = '2026-11-30T09:00:00Z'): Task => ({
  id, title: `task ${id}`, description: '', assignee: 'ceo', status, status_reason: null, created_at: updated_at, updated_at,
})
const ev = (seq: number, kind = 'task.created', payload: Record<string, unknown> = {}): OrgEvent => ({
  seq, kind, actor: 'ceo', payload, task_id: null, created_at: '2026-11-30T10:00:00Z',
})

describe('Today', () => {
  it('counts a task and the alert that links to it once', () => {
    const d = decisions([alert('a', { link: '/tasks/t1' })], [task('t1', 'awaiting_approval'), task('t2', 'awaiting_info')])
    expect(d.map((x) => x.id).sort()).toEqual(['alert:a', 'task:t2'])
  })

  it('lists unread action-needed alerts and tasks awaiting the founder, newest first', () => {
    const d = decisions(
      [alert('a'), alert('read', { read_at: '2026-11-30T11:00:00Z' }), alert('info', { action_needed: false })],
      [task('t1', 'awaiting_approval', '2026-11-30T11:00:00Z'), task('t2', 'running'), task('t3', 'awaiting_info')],
    )
    expect(d.map((x) => x.id)).toEqual(['task:t1', 'alert:a', 'task:t3'])
    expect(d[0]!.detail).toBe('Waiting for your approval')
    expect(d[0]!.href).toBe('/tasks/t1')
    expect(decisions(undefined, undefined)).toEqual([])
  })

  it('says how many things need the founder', () => {
    expect(leadText(0)).toBe('Nothing needs you right now.')
    expect(leadText(1)).toBe('One thing needs you.')
    expect(leadText(3)).toBe('3 things need you.')
  })

  it('merges stored and live events without duplicates, newest first', () => {
    expect(mergeEvents([ev(1), ev(2)], [ev(2), ev(3)], 2).map((e) => e.seq)).toEqual([3, 2])
    expect(mergeEvents(undefined, [])).toEqual([])
  })

  it('describes events in plain language', () => {
    expect(eventText(ev(1, 'message', { from: 'ceo', to: 'qa' }))).toBe('ceo messaged qa')
    expect(eventText(ev(1, 'task.status', { from: 'ready', to: 'awaiting_info' }))).toBe('ceo moved a task to awaiting info')
    expect(eventText(ev(1, 'run.finished'))).toBe('ceo finished a run')
    expect(eventText(ev(1, 'something.new'))).toBe('ceo something.new')
  })

  it('formats relative times', () => {
    const now = Date.parse('2026-11-30T12:00:00Z')
    expect(ago('2026-11-30T11:59:40Z', now)).toBe('just now')
    expect(ago('2026-11-30T11:55:00Z', now)).toMatch(/5 min/)
    expect(ago('2026-11-30T09:00:00Z', now)).toMatch(/3 h/)
    expect(ago('2026-11-29T12:00:00Z', now)).toMatch(/yesterday|1 day/)
    expect(ago('2026-10-01T12:00:00Z', now)).not.toMatch(/ago/)
    expect(ago('not a date', now)).toBe('')
  })
})

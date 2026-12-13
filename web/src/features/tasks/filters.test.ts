import { describe, expect, it } from 'vitest'
import type { Task } from '@/lib/api'
import { ALL, columnItems, filterTasks } from './TasksPage'

const t = (id: string, title: string, assignee: string, status: string, updated_at: string): Task => ({
  id, title, description: '', assignee, status, status_reason: null, created_at: updated_at, updated_at,
})
const tasks = [
  t('1', 'Draft hiring plan', 'ceo', 'completed', '2026-11-30T01:00:00Z'),
  t('2', 'Check backups', 'qa', 'running', '2026-11-30T02:00:00Z'),
  t('3', 'hiring follow-up', 'qa', 'completed', '2026-11-30T03:00:00Z'),
]

describe('task board filters', () => {
  it('searches titles case-insensitively and filters by assignee and status', () => {
    expect(filterTasks(tasks, { q: 'HIRING', assignee: ALL, status: ALL }).map((x) => x.id)).toEqual(['1', '3'])
    expect(filterTasks(tasks, { q: 'hiring', assignee: 'qa', status: ALL }).map((x) => x.id)).toEqual(['3'])
    expect(filterTasks(tasks, { q: ' ', assignee: ALL, status: 'running' }).map((x) => x.id)).toEqual(['2'])
  })

  it('orders a column by last update and caps it', () => {
    const many = Array.from({ length: 25 }, (_, i) => t(`d${i}`, 'x', 'ceo', 'completed', `2026-11-${String(i + 1).padStart(2, '0')}T00:00:00Z`))
    const capped = columnItems(many, ['completed'], 20)
    expect(capped.items).toHaveLength(20)
    expect(capped.hidden).toBe(5)
    expect(capped.items[0]!.id).toBe('d24')
    expect(columnItems(many, ['completed'], null)).toEqual({ items: expect.any(Array), hidden: 0 })
    expect(columnItems(tasks, ['completed'], 20).items.map((x) => x.id)).toEqual(['3', '1'])
  })
})

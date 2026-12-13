import type { AlertItem, OrgEvent, Task } from '@/lib/api'

export const AWAITING_FOUNDER = ['awaiting_approval', 'awaiting_info']
export const RUNNING = ['running', 'verifying']

export type Decision = { id: string; title: string; detail: string; href: string; at: string; kind: 'alert' | 'task' }

/** What needs the founder: unread action-needed alerts and tasks waiting on them, newest first. */
export function decisions(alerts: AlertItem[] | undefined, tasks: Task[] | undefined): Decision[] {
  const fromAlerts: Decision[] = (alerts ?? [])
    .filter((a) => a.action_needed && !a.read_at)
    .map((a) => ({ id: `alert:${a.id}`, title: a.title, detail: `From ${a.role}`, href: a.link, at: a.created_at, kind: 'alert' }))
  const alertLinks = new Set(fromAlerts.map((a) => a.href))
  const fromTasks: Decision[] = (tasks ?? [])
    .filter((t) => AWAITING_FOUNDER.includes(t.status) && !alertLinks.has(`/tasks/${encodeURIComponent(t.id)}`))
    .map((t) => ({
      id: `task:${t.id}`,
      title: t.title,
      detail: t.status === 'awaiting_approval' ? 'Waiting for your approval' : 'Waiting for information from you',
      href: `/tasks/${encodeURIComponent(t.id)}`,
      at: t.updated_at,
      kind: 'task',
    }))
  return [...fromAlerts, ...fromTasks].sort((a, b) => b.at.localeCompare(a.at))
}

export function leadText(n: number): string {
  if (n === 0) return 'Nothing needs you right now.'
  return n === 1 ? 'One thing needs you.' : `${n} things need you.`
}

/** Stored events plus live ones, de-duplicated, newest first. */
export function mergeEvents(stored: OrgEvent[] | undefined, live: OrgEvent[], limit = 8): OrgEvent[] {
  const bySeq = new Map<number, OrgEvent>()
  for (const e of [...(stored ?? []), ...live]) bySeq.set(e.seq, e)
  return [...bySeq.values()].sort((a, b) => b.seq - a.seq).slice(0, limit)
}

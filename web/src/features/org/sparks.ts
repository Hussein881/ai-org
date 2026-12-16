import type { OrgEvent } from '@/lib/api'

/** A short flash on one role's card: it just did something (a model call, a tool step, a new task). */
export type Spark = { id: number; slug: string; label: string; until: number }

export const SPARK_MS = 1800

const str = (v: unknown) => (typeof v === 'string' && v ? v : null)

/** Which card (if any) an event lights up, and with what word. Only events whose target is a role
 *  slug qualify: provider names ("claude_cli") are actors on usage events and run.finished comes from
 *  "echo-worker", so those take the role from the payload or are skipped. */
export function sparkOf(e: Pick<OrgEvent, 'kind' | 'actor' | 'payload'>): { slug: string; label: string } | null {
  const p = e.payload ?? {}
  switch (e.kind) {
    case 'usage.recorded': {
      const slug = str(p.role)
      return slug ? { slug, label: 'model call' } : null
    }
    case 'run.step':
      return { slug: str(p.role) ?? e.actor, label: 'tool step' }
    case 'task.created': {
      const slug = str(p.assignee)
      return slug ? { slug, label: 'new task' } : null
    }
    case 'role.status':
      return str(p.status) === 'working' && str(p.slug) ? { slug: p.slug as string, label: 'started' } : null
    case 'briefing.written':
      return { slug: e.actor, label: 'briefing' }
    default:
      return null
  }
}

/** A task handed from one role to another travels along the chart like a message (S24). */
export function handoffOf(e: Pick<OrgEvent, 'kind' | 'actor' | 'payload'>): { from: string; to: string } | null {
  if (e.kind !== 'task.created') return null
  const to = str(e.payload?.assignee)
  return to && e.actor && e.actor !== to ? { from: e.actor, to } : null
}

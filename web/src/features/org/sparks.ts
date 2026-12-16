import type { OrgEvent } from '@/lib/api'

/** A short flash on one role's card: it just did something (a model call, a tool step, a new task).
 *  `taskId` instead of a slug: the card is the task's assignee, resolved by the page (run.finished). */
export type Spark = { id: number; slug?: string; taskId?: string; label: string; until: number }
export type SparkTarget = { slug: string; label: string } | { taskId: string; label: string }

export const SPARK_MS = 1800

const str = (v: unknown) => (typeof v === 'string' && v ? v : null)

/** Which card (if any) an event lights up, and with what word. The target is always a role: provider
 *  names ("claude_cli") are actors on usage events, so the role comes from the payload; run.finished
 *  comes from "echo-worker", so it names the task and the page lights the task's assignee. */
export function sparkOf(e: Pick<OrgEvent, 'kind' | 'actor' | 'payload' | 'task_id'>): SparkTarget | null {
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
    case 'run.finished':
      return e.task_id ? { taskId: e.task_id, label: 'done' } : null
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

/** Sparks with a role to light: a task-targeted spark takes its task's assignee (unknown task: dropped). */
export function resolveSparks(sparks: Spark[], assigneeOf: (taskId: string) => string | undefined): (Spark & { slug: string })[] {
  const out: (Spark & { slug: string })[] = []
  for (const s of sparks) {
    const slug = s.slug ?? (s.taskId ? assigneeOf(s.taskId) : undefined)
    if (slug) out.push({ ...s, slug })
  }
  return out
}

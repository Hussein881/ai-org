import type { OrgEvent } from '@/lib/api'

const TEXT: Record<string, string> = {
  'task.created': 'created a task',
  'task.status': 'moved a task',
  'run.output': 'produced output',
  'run.finished': 'finished a run',
  'run.failed': 'had a run fail',
  'run.abandoned': 'abandoned a run',
  'role.status': 'changed status',
  'control.stopped': 'stopped all work',
  'control.resumed': 'resumed work',
  'constitution.version': 'saved a new constitution',
  'briefing.written': 'wrote a briefing',
  'alert.created': 'raised an alert',
  'usage.recorded': 'called a model',
  'auth.login': 'signed in',
  'approval.decided': 'decided on a plan',
  'message.rejected': 'had a message refused',
}

/** Plain-language line for an org event (actor first). Unknown kinds fall back to the raw kind. */
export function eventText(e: Pick<OrgEvent, 'kind' | 'actor' | 'payload'>): string {
  if (e.kind === 'message') {
    const p = e.payload as { from?: unknown; to?: unknown; escalation?: unknown }
    if (typeof p.from === 'string' && typeof p.to === 'string')
      return `${p.from} ${p.escalation === true ? 'escalated to' : 'messaged'} ${p.to}`
  }
  if (e.kind === 'task.status') {
    const to = (e.payload as { to?: unknown }).to
    if (typeof to === 'string') return `${e.actor} moved a task to ${to.replace(/_/g, ' ')}`
  }
  return `${e.actor} ${TEXT[e.kind] ?? e.kind}`
}

/** Short label for the org card's "last activity" line. */
export const activityText = (kind: string) => TEXT[kind] ?? kind.replace(/[._]/g, ' ')

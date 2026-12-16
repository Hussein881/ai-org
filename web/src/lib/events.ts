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
  'run.started': 'started a run',
  'run.step': 'used tools',
  'gateway.queued': 'is waiting for quota',
  'build.started': 'started a build step',
  'build.finished': 'finished a build step',
  'task.stuck': 'requeued a stuck task',
  'task.dead_lettered': 'gave up on a stuck task',
  'digest.computed': 'counted the daily numbers',
  'push.completed': 'pushed main and tags to origin',
  'push.failed': 'could not push to origin',
}

type Step = { tool?: unknown; target?: unknown; ms?: unknown; ok?: unknown }

/** "Edit app/x.py (4.1 s)" for one tool step; a failed one says so. Never shows more than the event holds. */
export function stepText(s: Step): string {
  const tool = typeof s.tool === 'string' ? s.tool : 'tool'
  const target = typeof s.target === 'string' && s.target ? ` ${s.target}` : ''
  const bits = [...(typeof s.ms === 'number' ? [`${(s.ms / 1000).toFixed(1)} s`] : []), s.ok === false ? 'failed' : 'ok']
  return `${tool}${target} (${bits.join(', ')})`
}

/** The steps of a `run.step` event, in order (empty for anything else or a malformed payload). */
export function stepsOf(payload: Record<string, unknown>): string[] {
  const steps = payload.steps
  return Array.isArray(steps) ? steps.filter((s): s is Step => typeof s === 'object' && s !== null).map(stepText) : []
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

import type { ActivityItem, BuildRun } from '@/lib/api'
import { eventText, stepsOf } from '@/lib/events'

export const ANY = 'all'

/** One plain line for an activity item. Tool steps list what was done; nothing else is shown. */
export function describe(i: Pick<ActivityItem, 'kind' | 'actor' | 'payload'>): string {
  const p = i.payload as Record<string, unknown>
  if (i.kind === 'run.step') {
    const steps = stepsOf(p)
    const dropped = typeof p.dropped === 'number' && p.dropped > 0 ? ` (+${p.dropped} more)` : ''
    return steps.length ? `${steps.join(' · ')}${dropped}` : 'used tools'
  }
  if (i.kind === 'build.started') return `Build runner started ${String(p.slice ?? '')} (${String(p.model ?? 'model unknown')})`
  if (i.kind === 'build.finished') return `Build runner finished ${String(p.slice ?? '')}: ${String(p.outcome ?? 'done')}`
  if (i.kind === 'task.stuck' || i.kind === 'task.dead_lettered') {
    const next = i.kind === 'task.stuck' ? 'requeued once' : 'moved to the failed list'
    const quiet = typeof p.silent_s === 'number' ? ` for ${span(p.silent_s * 1000)}` : ''
    return `Stuck: no activity${quiet}, ${next}`
  }
  return eventText(i)
}

export const SEVERITY_LABEL: Record<string, string> = { info: 'Info', warn: 'Warning', error: 'Error' }
export const SEVERITY_DOT: Record<string, string> = {
  info: 'bg-status-idle',
  warn: 'bg-status-waiting',
  error: 'bg-status-blocked',
}

/** The filter options: "all" first, then the values sorted. */
export function options(values: string[], allLabel: string, label: (v: string) => string = (v) => v) {
  return [{ value: ANY, label: allLabel }, ...[...new Set(values)].sort().map((v) => ({ value: v, label: label(v) }))]
}

/** "1 h 20 m", "4 m 10 s", "35 s": how long a build step took, or has been running. */
export function span(ms: number): string {
  const s = Math.max(Math.round(ms / 1000), 0)
  if (s < 60) return `${s} s`
  if (s < 3600) return `${Math.floor(s / 60)} m ${s % 60} s`
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} m`
}

export function buildSpan(b: Pick<BuildRun, 'started_at' | 'finished_at'>, now = Date.now()): string {
  return span((b.finished_at ? Date.parse(b.finished_at) : now) - Date.parse(b.started_at))
}

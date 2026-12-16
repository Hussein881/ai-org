import type { Role, RoleActivity } from '@/lib/api'

export const WAIT_TEXT: Record<string, string> = {
  quota: 'Waiting: quota',
  approval: 'Waiting: approval',
  question: 'Waiting: question',
  sandbox: 'Waiting: sandbox',
  retry: 'Waiting: retry',
}

/** "45 s", "2 m 10 s", "1 h 5 m": how long a role's current run has been going. */
export function elapsed(sinceIso: string, now: number): string {
  const s = Math.max(Math.round((now - Date.parse(sinceIso)) / 1000), 0)
  if (Number.isNaN(s)) return ''
  if (s < 60) return `${s} s`
  if (s < 3600) return `${Math.floor(s / 60)} m ${s % 60} s`
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} m`
}

/** The state the card shows. The live activity wins; without it the role's stored status stands
 *  (a role can be "working" on something that is not a task, like writing a briefing). */
export function stateOf(role: Role, a?: RoleActivity): { status: string; label: string | null } {
  if (a?.state === 'waiting' && a.waiting) return { status: 'waiting', label: WAIT_TEXT[a.waiting] ?? 'Waiting' }
  if (a?.state === 'working') return { status: 'working', label: 'Working' }
  return { status: role.status, label: null }
}

/** The second line of the card: what the role is on right now, else what it waits for. */
export function metaText(a: RoleActivity | undefined, now?: number): string | null {
  if (!a) return null
  if (a.state === 'working') {
    const bits = [a.step, a.since && now !== undefined ? elapsed(a.since, now) : null].filter(Boolean)
    return bits.length ? bits.join(' · ') : null
  }
  if (a.state === 'waiting') {
    if ((a.waiting === 'quota' || a.waiting === 'retry') && a.waiting_until) {
      const at = new Date(a.waiting_until)
      return `until ${at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`
    }
    return a.task_title ? null : 'Needs a decision'
  }
  return null
}

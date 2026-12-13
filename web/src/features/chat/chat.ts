import type { ChatMessage } from '@/lib/api'

export const SUGGESTIONS = ['What happened overnight?', 'Ask Engineering to look at…', '@CEO what is the plan this week?']

/** A reply the worker has not filled in for this long is probably not coming (worker offline). */
export const STALE_REPLY_MS = 3 * 60 * 1000

export function isWaiting(m: ChatMessage) {
  return m.status === 'pending' || m.status === 'working'
}

export function isStale(m: ChatMessage, now: number) {
  return isWaiting(m) && now - new Date(m.created_at).getTime() > STALE_REPLY_MS
}

export type RefTarget =
  | { to: '/tasks/$taskId'; params: { taskId: string } }
  | { to: '/briefings/$briefingId'; params: { briefingId: string } }
  | { to: '/evidence/$kind/$recordId'; params: { kind: string; recordId: string } }

export function refTarget(kind: string, id: string): RefTarget {
  if (kind === 'task') return { to: '/tasks/$taskId', params: { taskId: id } }
  if (kind === 'briefing') return { to: '/briefings/$briefingId', params: { briefingId: id } }
  return { to: '/evidence/$kind/$recordId', params: { kind, recordId: id } }
}

export function senderLabel(sender: string, roleNames: Record<string, string>) {
  return sender === 'founder' ? 'You' : (roleNames[sender] ?? sender)
}

/** Enter sends; Shift+Enter inserts a newline; never while an IME composition is active. */
export function shouldSend(e: { key: string; shiftKey: boolean; isComposing?: boolean }) {
  return e.key === 'Enter' && !e.shiftKey && !e.isComposing
}

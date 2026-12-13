import { describe, expect, it } from 'vitest'
import type { ChatMessage } from '@/lib/api'
import { isStale, isWaiting, refTarget, senderLabel, shouldSend, STALE_REPLY_MS } from './chat'

const msg = (over: Partial<ChatMessage>): ChatMessage => ({
  id: 'm1',
  sender: 'chief-of-staff',
  recipient: 'founder',
  text: '',
  status: 'pending',
  source: 'model',
  refs: [],
  actions: [],
  created_at: new Date(0).toISOString(),
  ...over,
})

describe('chat helpers', () => {
  it('treats pending and working replies as waiting, done as not', () => {
    expect(isWaiting(msg({ status: 'pending' }))).toBe(true)
    expect(isWaiting(msg({ status: 'working' }))).toBe(true)
    expect(isWaiting(msg({ status: 'done' }))).toBe(false)
  })

  it('flags a reply as stale only after the timeout', () => {
    expect(isStale(msg({}), STALE_REPLY_MS - 1)).toBe(false)
    expect(isStale(msg({}), STALE_REPLY_MS + 1)).toBe(true)
    expect(isStale(msg({ status: 'done' }), STALE_REPLY_MS * 10)).toBe(false)
  })

  it('links records to the page that shows them', () => {
    expect(refTarget('task', 't1')).toEqual({ to: '/tasks/$taskId', params: { taskId: 't1' } })
    expect(refTarget('briefing', 'b1').to).toBe('/briefings/$briefingId')
    expect(refTarget('event', 'e1')).toEqual({ to: '/evidence/$kind/$recordId', params: { kind: 'event', recordId: 'e1' } })
  })

  it('labels senders with role names, falling back to the slug', () => {
    expect(senderLabel('founder', {})).toBe('You')
    expect(senderLabel('ceo', { ceo: 'CEO' })).toBe('CEO')
    expect(senderLabel('qa', {})).toBe('qa')
  })

  it('sends on Enter but not Shift+Enter or during IME composition', () => {
    expect(shouldSend({ key: 'Enter', shiftKey: false })).toBe(true)
    expect(shouldSend({ key: 'Enter', shiftKey: true })).toBe(false)
    expect(shouldSend({ key: 'Enter', shiftKey: false, isComposing: true })).toBe(false)
    expect(shouldSend({ key: 'a', shiftKey: false })).toBe(false)
  })
})

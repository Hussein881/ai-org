import { useGSAP } from '@gsap/react'
import { useQuery } from '@tanstack/react-query'
import gsap from 'gsap'
import { MessageCircle, X } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { api, THREAD_LIMIT } from '@/lib/api'
import { ago } from '@/lib/time'
import type { ConvoView } from './messages'

/** Pairs whose bubble already popped in during this page's life. */
export const popped = new Set<string>()

const fallback = (slug: string) => slug.replace(/-/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())

/** The conversation between two roles, on the line that joins them. Collapsed it is a small cloud
 *  with the latest line; selecting it opens the thread (newest at the bottom). Escape or the close
 *  button folds it back. Bodies come from GET /api/messages/thread, already redacted server-side. */
export function ConvoBubble({ c }: { c: ConvoView }) {
  const ref = useRef<HTMLDivElement>(null)
  const roles = useQuery({ queryKey: ['roles'], queryFn: api.roles })
  const name = (slug: string) => (slug === 'founder' ? 'Founder' : (roles.data?.find((r) => r.slug === slug)?.name ?? fallback(slug)))
  const closeRef = useRef<HTMLButtonElement>(null)
  const thread = useQuery({ queryKey: ['thread', c.key], queryFn: () => api.thread(c.a, c.b), staleTime: 5_000 })
  const more = (thread.data?.length ?? 0) > THREAD_LIMIT
  const msgs = (thread.data ?? []).slice(-THREAD_LIMIT)
  const last = msgs.at(-1)
  const listRef = useRef<HTMLOListElement>(null)

  // pop in only the first time this pair's bubble appears on the page (S25: a re-render or re-mount
  // must not replay it, or the bubble seems to pulse while you read it); on open, the panel grows
  useGSAP(
    () => {
      if (popped.has(c.key)) return
      popped.add(c.key)
      const mm = gsap.matchMedia()
      mm.add('(prefers-reduced-motion: no-preference)', () => {
        const cloud = ref.current?.querySelector('.convo-cloud')
        if (cloud) gsap.from(cloud, { scale: 0.5, autoAlpha: 0, duration: 0.45, ease: 'back.out(2)', transformOrigin: '50% 100%' })
      })
      return () => mm.revert()
    },
    { scope: ref },
  )
  useGSAP(
    () => {
      if (!c.open) return
      const mm = gsap.matchMedia()
      mm.add('(prefers-reduced-motion: no-preference)', () => {
        gsap
          .timeline({ defaults: { ease: 'power3.out' } })
          // opacity, not autoAlpha: the panel must stay focusable while it grows in
          .from('.convo-panel', { scale: 0.85, opacity: 0, duration: 0.3, transformOrigin: '50% 0%' })
          .from('.convo-msg', { y: 8, opacity: 0, duration: 0.25, stagger: 0.04 }, '-=0.12')
      })
      return () => mm.revert()
    },
    { scope: ref, dependencies: [c.open] },
  )
  useEffect(() => {
    if (c.open && listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight
  }, [c.open, msgs.length])
  // focus moves into the thread on open and back to the cloud on close (keyboard users stay put)
  const cloudRef = useRef<HTMLButtonElement>(null)
  const wasOpen = useRef(false)
  useEffect(() => {
    if (c.open) closeRef.current?.focus()
    else if (wasOpen.current) cloudRef.current?.focus()
    wasOpen.current = c.open
  }, [c.open])
  useEffect(() => {
    if (!c.open) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && c.onToggle(null)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [c.open, c])

  const title = `${name(c.a)} ↔ ${name(c.b)}`
  return (
    <div ref={ref} className="nodrag nopan nowheel pointer-events-auto relative" data-testid="convo-bubble">
      {c.open ? (
        // non-modal on purpose (S24 decision): the chart stays live and clickable behind it, so no focus
        // trap; focus moves in on open, back to the cloud on close, and Escape closes it
        <div role="dialog" aria-modal="false" aria-label={`Conversation: ${title}`} className={`convo-panel ${c.escalation ? 'convo-escalation' : ''}`}>
          <div className="flex items-center gap-2 border-b px-3 py-2">
            <MessageCircle aria-hidden className="size-4 text-[var(--org-request)]" />
            <span className="min-w-0 flex-1 truncate text-sm font-semibold">{title}</span>
            {c.escalation && <span className="convo-tag">Escalation</span>}
            <button ref={closeRef} type="button" aria-label="Close conversation" onClick={() => c.onToggle(null)} className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring">
              <X className="size-4" />
            </button>
          </div>
          <ol ref={listRef} aria-label="Messages" className="max-h-64 space-y-2 overflow-y-auto px-3 py-2.5">
            {thread.isPending && <li className="text-xs text-muted-foreground">Loading the conversation…</li>}
            {thread.isError && (
              <li role="alert" className="text-xs text-status-blocked">
                Couldn't load it.{' '}
                <button type="button" className="underline" onClick={() => void thread.refetch()}>
                  Try again
                </button>
              </li>
            )}
            {thread.isSuccess && msgs.length === 0 && <li className="text-xs text-muted-foreground">No messages saved for this pair yet.</li>}
            {msgs.map((m) => {
              const mine = m.sender === c.a
              return (
                <li key={m.id} className={`convo-msg flex flex-col ${mine ? 'items-start' : 'items-end'}`}>
                  <span className="mb-0.5 text-[10.5px] text-muted-foreground">
                    {name(m.sender)} · {m.purpose.replace(/_/g, ' ')} · {ago(m.created_at, thread.dataUpdatedAt)}
                  </span>
                  <span className={`convo-say ${mine ? 'convo-say-a' : 'convo-say-b'} ${m.escalation ? 'convo-say-esc' : ''} ${m.hidden ? 'italic opacity-70' : ''}`}>
                    {m.body || '(no text)'}
                  </span>
                </li>
              )
            })}
          </ol>
        </div>
      ) : (
        <button
          ref={cloudRef}
          type="button"
          aria-expanded={false}
          onClick={() => c.onToggle(c.key)}
          className={`convo-cloud ${c.escalation ? 'convo-escalation' : ''}`}
        >
          {/* the accessible name is the visible text plus hidden words around it (S25: an aria-label
              that left out the visible count failed axe's label-in-name check) */}
          <span className="sr-only">Conversation: {title}. {last ? 'Latest from ' : ''}</span>
          <MessageCircle aria-hidden className="size-3.5 shrink-0 text-[var(--org-request)]" />
          <span className="min-w-0 truncate">
            <span className="font-semibold">{name(last?.sender ?? c.from)}:</span>{' '}
            {last ? last.body : thread.isPending ? '…' : 'sent a message'}
          </span>
          {msgs.length > 1 && (
            <span className="convo-count">
              {more ? `${THREAD_LIMIT}+` : msgs.length}
              <span className="sr-only"> messages</span>
            </span>
          )}
          <span className="sr-only">. Open</span>
        </button>
      )}
    </div>
  )
}

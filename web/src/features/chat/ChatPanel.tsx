import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { MessageSquare, Send, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { api, type ChatMessage } from '@/lib/api'
import { isStale, isWaiting, refTarget, senderLabel, shouldSend, SUGGESTIONS } from './chat'

const OPEN_KEY = 'chat-open'
const DESKTOP = '(min-width: 768px)'

function useDesktop() {
  const [desktop, setDesktop] = useState(() => window.matchMedia(DESKTOP).matches)
  useEffect(() => {
    const mq = window.matchMedia(DESKTOP)
    const on = () => setDesktop(mq.matches)
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])
  return desktop
}

/** Open state lives here so the header button and the panel agree. The docked desktop panel is
 * remembered per browser; on a phone the chat is a full-screen sheet and always starts closed. */
export function useChatOpen() {
  const [open, setOpen] = useState(() => localStorage.getItem(OPEN_KEY) === '1' && window.matchMedia(DESKTOP).matches)
  const set = (v: boolean) => {
    localStorage.setItem(OPEN_KEY, v ? '1' : '0')
    setOpen(v)
  }
  return [open, set] as const
}

export function ChatButton({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <Button
      variant="ghost"
      size="icon"
      className="max-md:size-10"
      aria-label="Chat with the organization"
      aria-expanded={open}
      aria-pressed={open}
      onClick={onToggle}
    >
      <MessageSquare className="size-4" aria-hidden />
    </Button>
  )
}

function Bubble({ m, names, now, onCorrect }: { m: ChatMessage; names: Record<string, string>; now: number; onCorrect: (m: ChatMessage) => void }) {
  const mine = m.sender === 'founder'
  const waiting = isWaiting(m)
  return (
    <li className={`flex flex-col gap-1 ${mine ? 'items-end' : 'items-start'}`}>
      <span className="px-1 text-xs text-muted-foreground">{senderLabel(m.sender, names)}</span>
      <div
        className={`max-w-[92%] rounded-xl px-3 py-2 text-sm break-words whitespace-pre-wrap ${
          mine ? 'bg-primary text-primary-foreground' : 'border bg-card'
        }`}
      >
        {waiting ? (
          <span className="text-muted-foreground" role="status">
            {isStale(m, now) ? 'No reply yet. The worker may be offline; this will be answered when it is back.' : 'Thinking…'}
          </span>
        ) : (
          m.text
        )}
      </div>
      {!mine && m.refs.length > 0 && (
        <ul className="flex max-w-[92%] flex-wrap gap-1 px-1" aria-label="Records cited">
          {m.refs.map((r) => {
            const t = refTarget(r.kind, r.id)
            return (
              <li key={`${r.kind}:${r.id}`}>
                <Link
                  {...t}
                  className="inline-flex max-w-56 items-center gap-1 truncate rounded-md border bg-muted px-1.5 py-0.5 text-xs hover:bg-accent focus-visible:outline-2 focus-visible:outline-ring"
                  title={r.label}
                >
                  <span className="text-muted-foreground">{r.kind.replace(/_/g, ' ')}</span>
                  <span className="truncate">{r.label}</span>
                </Link>
              </li>
            )
          })}
        </ul>
      )}
      {!mine && !waiting && m.source !== 'action' && (
        <Button variant="link" size="sm" className="h-auto px-1 py-0 text-xs text-muted-foreground" onClick={() => onCorrect(m)}>
          Correct this
        </Button>
      )}
    </li>
  )
}

function ChatBody({ onClose }: { onClose?: () => void }) {
  const qc = useQueryClient()
  const [text, setText] = useState('')
  const [about, setAbout] = useState<ChatMessage | null>(null) // the reply "Correct this" was pressed on
  const [now, setNow] = useState(() => Date.now())
  const endRef = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const history = useQuery({ queryKey: ['chat'], queryFn: api.chat })
  const roles = useQuery({ queryKey: ['roles'], queryFn: api.roles })
  const names = useMemo(() => Object.fromEntries((roles.data ?? []).map((r) => [r.slug, r.name])), [roles.data])
  const send = useMutation({
    mutationFn: (v: { text: string; about?: string }) => api.postChat(v.text, v.about),
    onSuccess: () => {
      setText('')
      setAbout(null)
      void qc.invalidateQueries({ queryKey: ['chat'] })
      void qc.invalidateQueries({ queryKey: ['tasks'] })
    },
  })
  const messages = history.data ?? []
  const waiting = messages.some(isWaiting)

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: 'end' })
  }, [messages.length, waiting])
  useEffect(() => {
    if (!waiting) return
    const t = window.setInterval(() => setNow(Date.now()), 15000)
    return () => window.clearInterval(t)
  }, [waiting])

  const submit = () => {
    const t = text.trim()
    if (t && !send.isPending) send.mutate({ text: t, about: about?.id })
  }
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (shouldSend({ key: e.key, shiftKey: e.shiftKey, isComposing: e.nativeEvent.isComposing })) {
      e.preventDefault()
      submit()
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-12 shrink-0 items-center justify-between border-b px-3">
        <h2 className="text-sm font-semibold">Chat</h2>
        {onClose && (
          <Button variant="ghost" size="icon" className="max-md:size-10" aria-label="Close chat" onClick={onClose}>
            <X className="size-4" aria-hidden />
          </Button>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3">
        {history.isPending && <Skeleton className="h-24 w-full" />}
        {history.isError && (
          <Alert variant="destructive">
            <AlertDescription>Couldn't load the conversation: {history.error.message}</AlertDescription>
          </Alert>
        )}
        {history.data && messages.length === 0 && (
          <div className="space-y-2 text-sm text-muted-foreground">
            <p>Talk to your Chief of Staff. Start with @CEO to talk to the CEO instead.</p>
            <ul className="space-y-1">
              {SUGGESTIONS.map((s) => (
                <li key={s}>
                  <button
                    type="button"
                    className="rounded-md border px-2 py-1 text-left hover:bg-accent focus-visible:outline-2 focus-visible:outline-ring"
                    onClick={() => {
                      setText(s.endsWith('…') ? s.slice(0, -1) + ' ' : s)
                      input.current?.focus()
                    }}
                  >
                    {s}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        {messages.length > 0 && (
          <div role="log" aria-live="polite" aria-label="Conversation">
            <ul className="space-y-3">
              {messages.map((m) => (
                <Bubble
                  key={m.id}
                  m={m}
                  names={names}
                  now={now}
                  onCorrect={(target) => {
                    setAbout(target)
                    setText((t) => (t.trim() ? t : 'correct: '))
                    input.current?.focus()
                  }}
                />
              ))}
            </ul>
            <div ref={endRef} aria-hidden />
          </div>
        )}
      </div>
      <form
        className="shrink-0 space-y-2 border-t p-3"
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
      >
        {send.isError && (
          <Alert variant="destructive">
            <AlertDescription>
              {send.error.message === 'Earlier messages are still waiting for an answer'
                ? 'Earlier messages are still waiting for an answer. Try again in a moment.'
                : `Couldn't send: ${send.error.message}`}
            </AlertDescription>
          </Alert>
        )}
        {about && (
          <div className="flex items-center gap-2 rounded-md border bg-muted px-2 py-1 text-xs">
            <span className="min-w-0 flex-1 truncate">
              <span className="text-muted-foreground">Correcting: </span>
              {about.text.slice(0, 80)}
            </span>
            <Button type="button" variant="ghost" size="icon-sm" aria-label="Stop correcting that reply" onClick={() => setAbout(null)}>
              <X className="size-3" aria-hidden />
            </Button>
          </div>
        )}
        <div className="flex items-end gap-2">
          <Textarea
            ref={input}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKey}
            maxLength={4000}
            rows={2}
            className="max-h-40 min-h-11 resize-none"
            aria-label="Message to the organization"
            placeholder="Ask, or tell the org what to do"
          />
          <Button type="submit" size="icon" className="size-11 shrink-0" aria-label="Send" disabled={!text.trim() || send.isPending}>
            <Send className="size-4" aria-hidden />
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">Enter sends, Shift+Enter adds a line.</p>
      </form>
    </div>
  )
}

/** Docked on desktop, a sheet on phones. Mounted once in the shell, so every page has it. */
export function ChatPanel({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  const desktop = useDesktop()
  if (desktop) {
    return open ? (
      <aside aria-label="Chat" className="flex w-96 shrink-0 flex-col border-l bg-background">
        <ChatBody onClose={() => onOpenChange(false)} />
      </aside>
    ) : null
  }
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" showCloseButton={false} className="w-full max-w-none gap-0 sm:max-w-none">
        <SheetHeader className="sr-only">
          <SheetTitle>Chat with the organization</SheetTitle>
        </SheetHeader>
        <ChatBody onClose={() => onOpenChange(false)} />
      </SheetContent>
    </Sheet>
  )
}

import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ChevronRight } from 'lucide-react'
import { useId, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { describe, SEVERITY_DOT, SEVERITY_LABEL } from '@/features/activity/describe'
import { api, type ActivityItem } from '@/lib/api'
import { exact } from '@/lib/time'
import { RoleIcon } from './roleIcon'

const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })

/** One transaction: a summary row that opens to every field of the event, payload included. */
function Row({ item, name }: { item: ActivityItem; name: (slug: string) => string }) {
  const [open, setOpen] = useState(false)
  const uid = useId() // the same event can be open in the chart's log and a role's Log tab
  const who = item.role ?? item.actor
  const id = `txn-${item.seq}-${uid}`
  return (
    <li className="border-b last:border-b-0" data-kind={item.kind}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2.5 px-3 py-1.5 text-left text-sm hover:bg-muted/60 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
      >
        <ChevronRight aria-hidden className={`size-3.5 shrink-0 text-muted-foreground transition-transform ${open ? 'rotate-90' : ''}`} />
        <span role="img" aria-label={SEVERITY_LABEL[item.severity] ?? item.severity} className={`size-2 shrink-0 rounded-full ${SEVERITY_DOT[item.severity] ?? ''}`} />
        <time dateTime={item.created_at} title={exact(item.created_at)} className="w-[4.6rem] shrink-0 text-xs tabular-nums text-muted-foreground">
          {clock(item.created_at)}
        </time>
        <span className="flex w-36 shrink-0 items-center gap-1.5 truncate text-xs font-medium max-sm:hidden">
          <RoleIcon slug={who} className="size-3.5 shrink-0 text-muted-foreground" />
          <span className="truncate">{name(who)}</span>
        </span>
        <span className="min-w-0 flex-1 truncate">{describe(item)}</span>
        <code className="shrink-0 text-[10.5px] text-muted-foreground max-md:hidden">{item.kind}</code>
      </button>
      {open && (
        <div id={id} className="space-y-2 bg-muted/30 px-3 pb-3 pt-1 pl-9 text-xs">
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
            <dt className="text-muted-foreground">Event</dt>
            <dd className="tabular-nums">
              #{item.seq} · <code>{item.kind}</code>
            </dd>
            <dt className="text-muted-foreground">When</dt>
            <dd>{exact(item.created_at)}</dd>
            <dt className="text-muted-foreground">By</dt>
            <dd>
              {name(item.actor)}
              {item.role && item.role !== item.actor ? ` for ${name(item.role)}` : ''}
            </dd>
            {item.task_id && (
              <>
                <dt className="text-muted-foreground">Task</dt>
                <dd className="min-w-0 truncate">
                  <Link to="/tasks/$taskId" params={{ taskId: item.task_id }} className="underline underline-offset-4 hover:text-foreground">
                    {item.task_title ?? item.task_id}
                  </Link>
                </dd>
              </>
            )}
            {item.run_id && (
              <>
                <dt className="text-muted-foreground">Run</dt>
                <dd>
                  <code>{item.run_id}</code>
                </dd>
              </>
            )}
          </dl>
          <pre aria-label={`Details of event ${item.seq}`} tabIndex={0} className="max-h-72 overflow-auto rounded-md border bg-card p-2.5 text-[11px] leading-snug whitespace-pre-wrap break-all focus-visible:outline-2 focus-visible:outline-ring">
            {JSON.stringify(item.payload, null, 2)}
          </pre>
        </div>
      )}
    </li>
  )
}

/** Every transaction, newest first, 50 at a time; live events refresh it (the SSE handler
 *  invalidates ['activity']). `role` narrows it to what that role did or what was done on its tasks. */
export function TransactionLog({ role, className = '' }: { role?: string; className?: string }) {
  const roles = useQuery({ queryKey: ['roles'], queryFn: api.roles })
  const name = (slug: string) => (slug === 'founder' ? 'Founder' : (roles.data?.find((r) => r.slug === slug)?.name ?? slug))
  const q = useInfiniteQuery({
    queryKey: ['activity', 'log', role ?? null],
    queryFn: ({ pageParam }) => api.activity(role ? { role } : {}, pageParam),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (last) => last.next_before ?? undefined,
  })
  const items = q.data?.pages.flatMap((p) => p.items) ?? []
  return (
    <div className={className}>
      {q.isPending && (
        <div className="space-y-1.5 p-3" aria-label="Loading the log">
          <Skeleton className="h-6 w-full" />
          <Skeleton className="h-6 w-full" />
          <Skeleton className="h-6 w-4/5" />
        </div>
      )}
      {q.isError && (
        <p role="alert" className="p-3 text-sm text-status-blocked">
          Couldn't load the log: {q.error.message}{' '}
          <button type="button" className="underline" onClick={() => void q.refetch()}>
            Try again
          </button>
        </p>
      )}
      {q.isSuccess && items.length === 0 && <p className="p-3 text-sm text-muted-foreground">No transactions yet.</p>}
      {items.length > 0 && (
        <ol aria-label={role ? `Transactions of ${name(role)}` : 'All transactions'} className="text-sm">
          {items.map((i) => (
            <Row key={i.seq} item={i} name={name} />
          ))}
        </ol>
      )}
      {q.hasNextPage && (
        <div className="p-2 text-center">
          <Button size="sm" variant="ghost" disabled={q.isFetchingNextPage} onClick={() => void q.fetchNextPage()}>
            {q.isFetchingNextPage ? 'Loading…' : 'Load older'}
          </Button>
        </div>
      )}
    </div>
  )
}

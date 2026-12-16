import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { useLive } from '@/features/live/LiveContext'
import { api, type ActivityFilter, type ActivityItem, type BuildRun } from '@/lib/api'
import { ago, exact } from '@/lib/time'
import { ANY, buildSpan, describe, options, SEVERITY_DOT, SEVERITY_LABEL } from './describe'

type Opt = { value: string; label: string }

function FilterSelect({ label, value, onChange, items }: { label: string; value: string; onChange: (v: string) => void; items: Opt[] }) {
  return (
    <Select items={items} value={value} onValueChange={(v) => onChange((v as string | null) ?? ANY)}>
      <SelectTrigger aria-label={label} className="min-w-36">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {items.map((i) => (
          <SelectItem key={i.value} value={i.value}>
            {i.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

function Line({ item }: { item: ActivityItem }) {
  const text = describe(item)
  const who = item.role ?? item.actor
  const dot = SEVERITY_DOT[item.severity] ?? ''
  return (
    <li className="flex items-start gap-3 border-b py-2 text-sm last:border-b-0" data-severity={item.severity} data-kind={item.kind}>
      <span role="img" aria-label={SEVERITY_LABEL[item.severity] ?? item.severity} title={SEVERITY_LABEL[item.severity]} className={`mt-1.5 size-2.5 shrink-0 rounded-full ${dot}`} />
      <time dateTime={item.created_at} title={exact(item.created_at)} className="w-[5.5rem] shrink-0 whitespace-nowrap pt-0.5 text-xs tabular-nums text-muted-foreground">
        {new Date(item.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
      </time>
      <div className="min-w-0 flex-1">
        <p className="break-words">
          {item.kind === 'run.step' && <span className="font-medium">{who} · </span>}
          {text}
        </p>
        {item.task_title && (
          <p className="truncate text-xs text-muted-foreground">
            Task: {item.link?.startsWith('/tasks/') ? <Link to={item.link} className="underline underline-offset-4 hover:text-foreground">{item.task_title}</Link> : item.task_title}
          </p>
        )}
      </div>
      {item.link && !item.task_title && (
        <Link to={item.link} className="shrink-0 text-xs text-muted-foreground underline underline-offset-4 hover:text-foreground">
          Open
        </Link>
      )}
    </li>
  )
}

function Builds({ rows }: { rows: BuildRun[] }) {
  if (!rows.length) return null
  return (
    <section aria-label="Build runs" className="mb-4 rounded-xl border bg-card p-3">
      <h2 className="mb-2 text-sm font-medium">Build runner</h2>
      <ul className="space-y-1 text-sm">
        {rows.slice(0, 5).map((b) => (
          <li key={b.id} className="flex flex-wrap items-baseline gap-x-3">
            <span className="font-medium">{b.slice_id}</span>
            <span className="text-muted-foreground">{b.model || 'model unknown'}</span>
            <span className={b.finished_at ? (b.rc === 0 ? '' : 'text-status-blocked') : 'text-status-working'}>{b.finished_at ? b.outcome : 'running'}</span>
            <span className="tabular-nums text-muted-foreground" title={exact(b.started_at)}>
              {buildSpan(b)} · started {ago(b.started_at)}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

export function ActivityPage() {
  const [filter, setFilter] = useState<Record<'role' | 'task' | 'kind' | 'severity', string>>({ role: ANY, task: ANY, kind: ANY, severity: ANY })
  const { conn } = useLive()
  const active: ActivityFilter = Object.fromEntries(Object.entries(filter).filter(([, v]) => v !== ANY))
  const roles = useQuery({ queryKey: ['roles'], queryFn: api.roles })
  const tasks = useQuery({ queryKey: ['tasks'], queryFn: api.tasks })
  const builds = useQuery({ queryKey: ['activity', 'builds'], queryFn: api.buildRuns })
  const log = useInfiniteQuery({
    queryKey: ['activity', 'log', active],
    queryFn: ({ pageParam }) => api.activity(active, pageParam),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (last) => last.next_before ?? undefined,
  })
  const items = log.data?.pages.flatMap((p) => p.items) ?? []
  const kinds = log.data?.pages[0]?.kinds ?? []
  const set = (k: keyof typeof filter) => (v: string) => setFilter((f) => ({ ...f, [k]: v }))
  const filtered = Object.values(filter).some((v) => v !== ANY)

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-5xl px-4 py-6 md:px-8">
        <PageHeader
          title="Activity"
          description="Everything the organization is doing, as it happens: each model call's tool steps, runs, approvals and builds."
          actions={
            <span role="status" className="text-xs text-muted-foreground">
              {conn === 'live' ? 'Updating live' : 'Reconnecting…'}
            </span>
          }
        />
        <Builds rows={builds.data ?? []} />
        <div role="group" aria-label="Filters" className="mb-4 flex flex-wrap gap-2">
          <FilterSelect label="Role" value={filter.role} onChange={set('role')} items={options((roles.data ?? []).map((r) => r.slug), 'All roles')} />
          <FilterSelect
            label="Task"
            value={filter.task}
            onChange={set('task')}
            items={[{ value: ANY, label: 'All tasks' }, ...(tasks.data ?? []).slice(0, 40).map((t) => ({ value: t.id, label: t.title.length > 40 ? `${t.title.slice(0, 39)}…` : t.title }))]}
          />
          <FilterSelect label="Kind" value={filter.kind} onChange={set('kind')} items={options(kinds, 'All kinds')} />
          <FilterSelect
            label="Severity"
            value={filter.severity}
            onChange={set('severity')}
            items={[{ value: ANY, label: 'Any severity' }, { value: 'info', label: 'Info' }, { value: 'warn', label: 'Warning' }, { value: 'error', label: 'Error' }]}
          />
          {filtered && (
            <Button variant="ghost" size="sm" onClick={() => setFilter({ role: ANY, task: ANY, kind: ANY, severity: ANY })}>
              Clear filters
            </Button>
          )}
        </div>

        {log.isPending && <Skeleton className="h-64 w-full" />}
        {log.isError && (
          <Alert variant="destructive" role="alert">
            <AlertDescription>
              Could not load the activity log: {log.error.message}{' '}
              <Button size="sm" variant="outline" onClick={() => void log.refetch()}>
                Try again
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {log.data && items.length === 0 && (
          <p className="rounded-xl border border-dashed p-6 text-center text-sm text-muted-foreground">
            {filtered ? 'Nothing matches these filters.' : 'No activity yet. Assign a task to the CEO and watch it here.'}
          </p>
        )}
        {items.length > 0 && (
          <ol aria-label="Activity log" className="rounded-xl border bg-card px-3">
            {items.map((i) => (
              <Line key={i.seq} item={i} />
            ))}
          </ol>
        )}
        {log.hasNextPage && (
          <div className="mt-4 flex justify-center">
            <Button variant="outline" disabled={log.isFetchingNextPage} onClick={() => void log.fetchNextPage()}>
              {log.isFetchingNextPage ? 'Loading…' : 'Load older'}
            </Button>
          </div>
        )}
      </div>
    </div>
  )
}

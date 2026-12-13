import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { Skeleton } from '@/components/ui/skeleton'
import { alertsQuery } from '@/features/alerts/AlertBell'
import { useLive } from '@/features/live/LiveContext'
import { StatusRing } from '@/features/org/RoleCard'
import { describe as describeGauge, primaryLimit } from '@/features/usage/FuelGauges'
import { api } from '@/lib/api'
import { eventText } from '@/lib/events'
import { ago, exact } from '@/lib/time'
import { decisions, leadText, mergeEvents, RUNNING } from './today'

function Section({ id, title, action, children }: { id: string; title: string; action?: ReactNode; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="min-w-0">
      <div className="mb-2 flex items-baseline justify-between gap-2">
        <h2 id={id} className="text-section">{title}</h2>
        {action}
      </div>
      {children}
    </section>
  )
}

function Failed({ what, retry }: { what: string; retry: () => void }) {
  return (
    <Alert variant="destructive">
      <AlertDescription>
        Couldn't load {what}.{' '}
        <Button size="sm" variant="outline" onClick={retry}>Try again</Button>
      </AlertDescription>
    </Alert>
  )
}

const Empty = ({ children }: { children: ReactNode }) => <p className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">{children}</p>

const Time = ({ iso }: { iso: string }) => (
  <time dateTime={iso} title={exact(iso)} className="shrink-0 text-xs text-muted-foreground tabular-nums">{ago(iso)}</time>
)

function LatestBriefing() {
  const list = useQuery({ queryKey: ['briefings'], queryFn: api.briefings })
  const latest = list.data?.[0]
  const detail = useQuery({ queryKey: ['briefing', latest?.id], queryFn: () => api.briefing(latest!.id), enabled: !!latest })
  const action = <Link to="/briefings" className="text-xs text-muted-foreground hover:text-foreground">All briefings</Link>
  return (
    <Section id="today-briefing" title="Latest briefing" action={action}>
      {list.isPending && <Skeleton className="h-28 w-full" />}
      {list.isError && <Failed what="briefings" retry={() => void list.refetch()} />}
      {list.data && !latest && <Empty>No briefing yet. The Chief of Staff writes one every morning.</Empty>}
      {latest && (
        <div className="rounded-lg border bg-card p-4">
          <div className="flex items-baseline justify-between gap-2">
            <p className="text-sm font-medium">
              {new Date(`${latest.day}T12:00:00`).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })}
            </p>
            <Time iso={latest.created_at} />
          </div>
          {detail.isPending && <Skeleton className="mt-2 h-12 w-full" />}
          {detail.data && (
            <p className="mt-2 line-clamp-5 text-sm leading-relaxed text-muted-foreground">
              {detail.data.summary ?? `${latest.item_count} items, no written summary.`}
            </p>
          )}
          {detail.isError && <p className="mt-2 text-sm text-status-blocked">Couldn't load the summary.</p>}
          <Link
            to="/briefings/$briefingId"
            params={{ briefingId: latest.id }}
            className="mt-3 inline-block text-sm font-medium text-primary underline-offset-4 hover:underline"
          >
            Read the briefing
          </Link>
        </div>
      )}
    </Section>
  )
}

function FuelToday() {
  const q = useQuery({ queryKey: ['usage'], queryFn: api.usage, refetchInterval: 60_000 })
  const shown = q.data?.providers.filter((p) => p.enabled) ?? []
  return (
    <Section id="today-fuel" title="Fuel">
      {q.isPending && <Skeleton className="h-28 w-full" />}
      {q.isError && <Failed what="fuel" retry={() => void q.refetch()} />}
      {q.data && shown.length === 0 && <Empty>No providers are enabled.</Empty>}
      {shown.length > 0 && (
        <ul className="divide-y rounded-lg border bg-card">
          {shown.map((p) => {
            const l = primaryLimit(p)
            const pct = l && l.limit ? Math.min(100, (100 * l.used) / l.limit) : 0
            const used = l ? (l.unit === 'usd' ? `$${l.used.toFixed(2)} of $${l.limit.toFixed(2)}` : `${Math.round(l.used)} of ${Math.round(l.limit)}`) : 'no limit'
            return (
              <li key={p.provider} className="space-y-1.5 px-3 py-2.5" aria-label={describeGauge(p)}>
                <div className="flex justify-between gap-2 text-sm">
                  <span>
                    {p.label}
                    {l && <span className="text-muted-foreground"> · {l.window === '5h' ? 'per 5 hours' : l.window === 'day' ? 'today' : 'this month'}</span>}
                  </span>
                  <span className="text-muted-foreground tabular-nums">{used}</span>
                </div>
                <Progress value={pct} aria-hidden className={p.status === 'ok' ? '' : '[&_[data-slot=progress-indicator]]:bg-status-waiting'} />
              </li>
            )
          })}
        </ul>
      )}
    </Section>
  )
}

export function TodayPage() {
  const alerts = useQuery(alertsQuery)
  const tasks = useQuery({ queryKey: ['tasks'], queryFn: api.tasks })
  const roles = useQuery({ queryKey: ['roles'], queryFn: api.roles })
  const events = useQuery({ queryKey: ['events'], queryFn: api.events })
  const settings = useQuery({ queryKey: ['notify-settings'], queryFn: api.notifySettings })
  const { ticker } = useLive()

  const needed = decisions(alerts.data?.items, tasks.data)
  const running = tasks.data?.filter((t) => RUNNING.includes(t.status)) ?? []
  const working = roles.data?.filter((r) => r.status !== 'idle') ?? []
  const recent = mergeEvents(events.data, ticker)
  const loadingLead = alerts.isPending || tasks.isPending
  const leadUnknown = loadingLead || alerts.isError || tasks.isError

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-6xl px-4 py-6 md:px-8 md:py-8">
        <p className="text-sm text-muted-foreground">
          {new Date().toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })}
          {settings.data && <> · Daily briefing at {settings.data.briefing_time} ({settings.data.timezone})</>}
        </p>
        <h1 className="text-lead mt-1 mb-8">{leadUnknown ? 'Today' : leadText(needed.length)}</h1>

        <div className="grid gap-8 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
          <div className="space-y-8">
            <Section id="today-decisions" title="Decisions needed">
              {loadingLead && <Skeleton className="h-20 w-full" />}
              {(alerts.isError || tasks.isError) && (
                <Failed what="decisions" retry={() => { void alerts.refetch(); void tasks.refetch() }} />
              )}
              {!loadingLead && !alerts.isError && !tasks.isError && needed.length === 0 && (
                <Empty>You're clear. Escalations and tasks that wait on you show up here and in the bell.</Empty>
              )}
              {needed.length > 0 && (
                <ul className="divide-y rounded-lg border border-status-founder/40 bg-card">
                  {needed.map((d) => (
                    <li key={d.id} className="flex items-start gap-3 px-4 py-3">
                      <span aria-hidden className="mt-1.5 size-2 shrink-0 rounded-full bg-status-founder" />
                      <div className="min-w-0 flex-1">
                        <Link to={d.href} className="font-medium hover:underline">{d.title}</Link>
                        <p className="text-sm text-muted-foreground">{d.detail}</p>
                      </div>
                      <Time iso={d.at} />
                    </li>
                  ))}
                </ul>
              )}
            </Section>

            <Section id="today-running" title="Running now">
              {(tasks.isPending || roles.isPending) && <Skeleton className="h-16 w-full" />}
              {(roles.isError || tasks.isError) && (
                <Failed what="running work" retry={() => { void roles.refetch(); void tasks.refetch() }} />
              )}
              {tasks.data && roles.data && running.length === 0 && working.length === 0 && (
                <Empty>
                  Nothing is running. <Link to="/tasks" className="text-primary underline underline-offset-4">Assign a task</Link> to put the org to work.
                </Empty>
              )}
              {(running.length > 0 || working.length > 0) && (
                <div className="rounded-lg border bg-card">
                  {working.length > 0 && (
                    <ul aria-label="Roles at work" className="flex flex-wrap gap-x-5 gap-y-2 border-b px-4 py-3 text-sm last:border-b-0">
                      {working.map((r) => (
                        <li key={r.slug} className="flex items-center gap-2"><StatusRing status={r.status} />{r.name}</li>
                      ))}
                    </ul>
                  )}
                  {running.length > 0 && (
                    <ul aria-label="Running tasks" className="divide-y">
                      {running.map((t) => (
                        <li key={t.id} className="flex items-baseline gap-3 px-4 py-2.5">
                          <Link to="/tasks/$taskId" params={{ taskId: t.id }} className="min-w-0 flex-1 truncate text-sm hover:underline">{t.title}</Link>
                          <span className="text-xs text-muted-foreground">{t.assignee}</span>
                          <Time iso={t.updated_at} />
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </Section>

            <Section id="today-activity" title="Recent activity" action={<Link to="/org" className="text-xs text-muted-foreground hover:text-foreground">Org chart</Link>}>
              {events.isPending && <Skeleton className="h-24 w-full" />}
              {events.isError && <Failed what="activity" retry={() => void events.refetch()} />}
              {events.data && recent.length === 0 && <Empty>No activity yet.</Empty>}
              {recent.length > 0 && (
                <ol className="space-y-1.5 text-sm">
                  {recent.map((e) => (
                    <li key={e.seq} className="flex items-baseline gap-3">
                      <span className="min-w-0 flex-1 truncate">{eventText(e)}</span>
                      <Time iso={e.created_at} />
                    </li>
                  ))}
                </ol>
              )}
            </Section>
          </div>
          <div className="space-y-8">
            <LatestBriefing />
            <FuelToday />
          </div>
        </div>
      </div>
    </div>
  )
}

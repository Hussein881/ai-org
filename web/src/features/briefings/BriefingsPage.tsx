import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useParams } from '@tanstack/react-router'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { CorrectButton } from '@/features/corrections/CorrectButton'
import { api, evidenceHref, type Briefing } from '@/lib/api'

const day = (iso: string) =>
  new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })
const time = (iso: string) => new Date(iso).toLocaleString(undefined, { hour: '2-digit', minute: '2-digit', day: 'numeric', month: 'short' })

function StatusBadges({ b }: { b: Briefing }) {
  return (
    <>
      <Badge className="bg-muted text-muted-foreground">{b.trigger === 'scheduler' ? 'Scheduled' : 'On demand'}</Badge>
      {b.status === 'qa_failed' && <Badge className="bg-status-blocked/15 text-status-blocked">QA problems</Badge>}
    </>
  )
}

export function BriefingsPage() {
  const qc = useQueryClient()
  const list = useQuery({ queryKey: ['briefings'], queryFn: api.briefings })
  const settings = useQuery({ queryKey: ['notify-settings'], queryFn: api.notifySettings })
  const run = useMutation({
    mutationFn: api.runBriefing,
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['briefings'] }),
  })
  return (
    <div className="h-full overflow-y-auto">
    <div className="mx-auto max-w-3xl px-4 py-6 md:px-8">
      <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-page">Status briefings</h1>
        <Button variant="outline" size="sm" disabled={run.isPending} onClick={() => run.mutate()}>
          {run.isPending ? 'Writing…' : 'Write one now'}
        </Button>
      </div>
      <p className="mb-4 text-sm text-muted-foreground">
        The Chief of Staff writes one every morning
        {settings.data ? ` at ${settings.data.briefing_time} (${settings.data.timezone})` : ''}. Change the time in{' '}
        <Link to="/settings" className="underline">Settings</Link>.
      </p>
      {run.isError && (
        <Alert variant="destructive" className="mb-3">
          <AlertDescription>Couldn't write a briefing: {run.error.message}</AlertDescription>
        </Alert>
      )}
      {list.isPending && <Skeleton className="h-40 w-full" />}
      {list.isError && (
        <Alert variant="destructive">
          <AlertDescription>Couldn't load briefings: {list.error.message}</AlertDescription>
        </Alert>
      )}
      {list.data?.length === 0 && (
        <p className="text-muted-foreground">No briefings yet. The first one arrives at the next briefing time.</p>
      )}
      <ul className="grid gap-2">
        {list.data?.map((b) => (
          <li key={b.id}>
            <Link
              to="/briefings/$briefingId"
              params={{ briefingId: b.id }}
              className="flex flex-wrap items-center gap-2 rounded-xl border bg-card p-3 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
            >
              <span className="font-medium">{day(b.day)}</span>
              <StatusBadges b={b} />
              <span className="ml-auto text-sm text-muted-foreground">
                {b.item_count} item{b.item_count === 1 ? '' : 's'} · {time(b.created_at)}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
    </div>
  )
}

export function BriefingDetailPage() {
  const { briefingId } = useParams({ from: '/shell/briefings/$briefingId' })
  const q = useQuery({ queryKey: ['briefings', briefingId], queryFn: () => api.briefing(briefingId) })
  const b = q.data
  return (
    <div className="h-full overflow-y-auto">
    <div className="mx-auto max-w-3xl px-4 py-6 md:px-8">
      <Link to="/briefings" className="text-sm text-muted-foreground hover:text-foreground">
        ← All briefings
      </Link>
      {q.isPending && <Skeleton className="mt-3 h-60 w-full" />}
      {q.isError && (
        <Alert variant="destructive" className="mt-3">
          <AlertDescription>Couldn't load this briefing: {q.error.message}</AlertDescription>
        </Alert>
      )}
      {b && (
        <article className="mt-2">
          <header className="mb-4">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-page">{day(b.day)}</h1>
              <StatusBadges b={b} />
            </div>
            <p className="text-sm text-muted-foreground">
              Covers {time(b.window_start)} to {time(b.window_end)}
            </p>
          </header>
          {b.summary ? (
            <p className="mb-5 rounded-xl border bg-card p-4 leading-relaxed">{b.summary}</p>
          ) : (
            b.summary_note && <p className="mb-4 text-xs text-muted-foreground">No written summary ({b.summary_note}).</p>
          )}
          {b.qa_problems.length > 0 && (
            <Alert variant="destructive" className="mb-4">
              <AlertDescription>
                Deterministic QA found problems: {b.qa_problems.join('; ')}
              </AlertDescription>
            </Alert>
          )}
          {b.sections.length === 0 && <p className="text-muted-foreground">A quiet night: nothing to report.</p>}
          {b.sections.map((s) => (
            <section key={s.key} className="mb-5" aria-labelledby={`sec-${s.key}`}>
              <h2 id={`sec-${s.key}`} className="mb-2 text-sm font-semibold tracking-wide text-muted-foreground uppercase">
                {s.title}
              </h2>
              {s.overflow === -1 && <p className="text-sm text-status-blocked">This section failed to load.</p>}
              {s.items.length === 0 && s.overflow === 0 && <p className="text-sm text-muted-foreground">Nothing yet.</p>}
              <ul className="grid gap-1.5">
                {s.items.map((i) => (
                  <li key={i.id} className="flex flex-wrap items-baseline gap-x-2">
                    <span className="whitespace-pre-line">{i.text}</span>
                    <Link to={evidenceHref(i.evidence_kind, i.evidence_id)} className="text-xs text-muted-foreground underline hover:text-foreground">
                      evidence
                    </Link>
                    <CorrectButton kind="briefing_item" targetId={i.id} subject={`the briefing item "${i.text}"`} />
                  </li>
                ))}
              </ul>
              {s.overflow > 0 && <p className="mt-1 text-sm text-muted-foreground">and {s.overflow} more</p>}
            </section>
          ))}
        </article>
      )}
    </div>
    </div>
  )
}

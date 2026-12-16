import { useQuery } from '@tanstack/react-query'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { Skeleton } from '@/components/ui/skeleton'
import { api, type SystemHealth } from '@/lib/api'
import { ago, exact } from '@/lib/time'

type Snap = NonNullable<SystemHealth['snapshot']>
type OpsEvent = NonNullable<SystemHealth['last_backup']>

const OK = 'bg-status-working/15 text-foreground'
const BAD = 'bg-status-blocked/15 text-foreground'
const WARN = 'bg-status-waiting/20 text-foreground'

export function size(bytes: number): string {
  if (bytes >= 1 << 30) return `${(bytes / (1 << 30)).toFixed(1)} GB`
  if (bytes >= 1 << 20) return `${(bytes / (1 << 20)).toFixed(1)} MB`
  return `${Math.max(0, Math.floor(bytes / 1024))} KB`
}

const gb = (mb: number) => `${(mb / 1024).toFixed(1)} GB`

function When({ iso }: { iso: string }) {
  return (
    <time dateTime={iso} title={exact(iso)}>
      {ago(iso)}
    </time>
  )
}

function StatusCard({ title, ev, empty }: { title: string; ev: OpsEvent | null | undefined; empty: string }) {
  return (
    <Card size="sm">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          {title}
          {ev && <Badge className={ev.ok ? OK : BAD}>{ev.ok ? 'OK' : 'Failed'}</Badge>}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-1 text-sm">
        {ev ? (
          <>
            <p className="text-muted-foreground">
              <When iso={ev.at} />
            </p>
            <p className="break-words">{ev.detail}</p>
          </>
        ) : (
          <p className="text-muted-foreground">{empty}</p>
        )}
      </CardContent>
    </Card>
  )
}

const DEPLOY: Record<string, { label: string; tone: string }> = {
  requested: { label: 'Waiting to deploy', tone: WARN },
  running: { label: 'Deploying', tone: WARN },
  deployed: { label: 'Deployed', tone: OK },
  rolled_back: { label: 'Rolled back', tone: BAD },
  failed: { label: 'FAILED', tone: BAD },
}
const short = (sha: string) => sha.slice(0, 10)

/** S21 (D-055): ai-org deploys itself after a merge; what is owed now and how the last one ended. */
export function DeployCard({ dep }: { dep: SystemHealth['deploy'] }) {
  const now = dep ? (DEPLOY[dep.state] ?? UNKNOWN) : null
  const owed = dep && (dep.state === 'requested' || dep.state === 'running')
  return (
    <Card size="sm" aria-label="Last deploy">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          Last deploy
          {now && <Badge className={now.tone}>{now.label}</Badge>}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-1 text-sm">
        {!dep ? (
          <p className="text-muted-foreground">No deploy yet. ai-org deploys itself after a merge, when no task is running.</p>
        ) : (
          <>
            {owed && dep.commit && (
              <p>
                Next: commit <code className="font-mono">{short(dep.commit)}</code>
              </p>
            )}
            {owed && dep.waiting && <p className="break-words text-muted-foreground">Waiting: {dep.waiting}</p>}
            {dep.last_state ? (
              <p className="break-words">
                {(DEPLOY[dep.last_state] ?? UNKNOWN).label}
                {dep.last_commit && (
                  <>
                    {' '}
                    <code className="font-mono">{short(dep.last_commit)}</code>
                  </>
                )}
                {dep.last_finished_at && (
                  <span className="text-muted-foreground">
                    {' '}
                    · <When iso={dep.last_finished_at} />
                  </span>
                )}
              </p>
            ) : (
              <p className="text-muted-foreground">No finished deploy yet.</p>
            )}
            {dep.last_note && <p className="break-words text-muted-foreground">{dep.last_note}</p>}
          </>
        )}
      </CardContent>
    </Card>
  )
}

type CliAuth = Snap['cli_auth'][number]

const SIGN_IN: Record<string, { label: string; tone: string }> = {
  ok: { label: 'OK', tone: OK },
  expiring: { label: 'Ends soon', tone: WARN },
  failed: { label: 'FAILED', tone: BAD },
  missing: { label: 'Not installed', tone: WARN },
}
const UNKNOWN = { label: 'Unknown', tone: WARN }

function daysText(c: CliAuth): string {
  if (c.state === 'failed' || c.days_left == null) return c.state === 'ok' ? 'Expiry date not reported by the CLI.' : ''
  const d = Math.max(0, c.days_left)
  return `${d < 1 ? 'Less than a day' : `${Math.floor(d)} day${Math.floor(d) === 1 ? '' : 's'}`} left`
}

function SignIn({ s }: { s: Snap }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2" role="group" aria-label="CLI sign-in">
      {s.cli_auth.length === 0 && (
        <p className="text-sm text-muted-foreground sm:col-span-2">CLI sign-in has not been checked yet.</p>
      )}
      {s.cli_auth.map((c) => {
        const b = SIGN_IN[c.state] ?? UNKNOWN
        return (
          <Card size="sm" key={c.cli} aria-label={`${c.label} CLI sign-in`}>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-sm">
                {c.label} CLI sign-in
                <Badge className={b.tone}>{b.label}</Badge>
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-1 text-sm">
              {daysText(c) && <p className="font-medium">{daysText(c)}</p>}
              {c.expires_at && (
                <p className="text-muted-foreground">
                  Ends <time dateTime={c.expires_at}>{exact(c.expires_at)}</time>
                </p>
              )}
              {c.reason && <p className="break-words text-muted-foreground">{c.reason}</p>}
              {c.state === 'failed' && (
                <p className="break-words">Run {c.cli === 'claude_cli' ? 'claude auth login' : 'codex login'} on the server.</p>
              )}
            </CardContent>
          </Card>
        )
      })}
    </div>
  )
}

function Meter({ label, used, total, text }: { label: string; used: number; total: number; text: string }) {
  const pct = total > 0 ? Math.round((100 * used) / total) : 0
  return (
    <div className="space-y-1">
      <div className="flex justify-between gap-2 text-sm">
        <span>{label}</span>
        <span className="text-muted-foreground">{text}</span>
      </div>
      <Progress value={pct} aria-label={`${label} ${pct}% used`} />
    </div>
  )
}

function Resources({ s }: { s: Snap }) {
  const m = s.memory
  return (
    <Card size="sm">
      <CardHeader>
        <CardTitle className="text-sm">Resources</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <Meter
          label="Disk"
          used={s.disk.total_mb - s.disk.free_mb}
          total={s.disk.total_mb}
          text={`${gb(s.disk.free_mb)} free of ${gb(s.disk.total_mb)}`}
        />
        <Meter
          label="Memory"
          used={m.total_mb - m.available_mb}
          total={m.total_mb}
          text={`${gb(m.available_mb)} available of ${gb(m.total_mb)}`}
        />
        {m.swap_total_mb > 0 && (
          <Meter
            label="Swap"
            used={m.swap_total_mb - m.swap_free_mb}
            total={m.swap_total_mb}
            text={`${gb(m.swap_total_mb - m.swap_free_mb)} used of ${gb(m.swap_total_mb)}`}
          />
        )}
        <p className="text-sm">
          Load <span className="text-muted-foreground">(1, 5, 15 min, {s.cpus} CPUs):</span> {s.load.join(' · ')}
        </p>
      </CardContent>
    </Card>
  )
}

const ANY = { label: 'All networks', tone: WARN }
const SCOPE: Record<string, { label: string; tone: string }> = {
  tailnet: { label: 'Tailscale only', tone: OK },
  lan: { label: 'Local network', tone: WARN },
  any: ANY,
}

function Listeners({ s }: { s: Snap }) {
  const open = s.listeners.filter((l) => l.scope !== 'tailnet')
  return (
    <Card size="sm">
      <CardHeader>
        <CardTitle className="text-sm">Open ports</CardTitle>
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        <p className="text-muted-foreground">
          {open.length === 0
            ? 'Only Tailscale addresses accept connections.'
            : `${open.length} port(s) accept connections from outside Tailscale. SSH (22) is expected; anything else needs the founder's firewall step (docs/RUNBOOK.md).`}
        </p>
        {s.listeners.length > 0 && (
          <ul aria-label="Listening ports" className="divide-y">
            {s.listeners.map((l) => {
              const sc = SCOPE[l.scope] ?? ANY
              return (
                <li key={`${l.address}-${l.port}`} className="flex flex-wrap items-center gap-2 py-1.5">
                  <code className="font-medium">{l.port}</code>
                  <span className="break-all text-muted-foreground">{l.address}</span>
                  <Badge className={`ml-auto ${sc.tone}`}>{sc.label}</Badge>
                </li>
              )
            })}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}

function Storage({ s }: { s: Snap }) {
  const b = s.backups
  return (
    <Card size="sm">
      <CardHeader>
        <CardTitle className="text-sm">Backups and logs</CardTitle>
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        <p>
          {b.count === 0
            ? 'No backup sets on disk yet.'
            : `${b.count} backup set(s), ${size(b.total_bytes)} in total; newest ${b.newest} (${size(b.newest_bytes)}).`}
        </p>
        {s.logs.length > 0 && (
          <ul aria-label="Log files" className="divide-y">
            {s.logs.map((l) => (
              <li key={l.name} className="flex justify-between gap-2 py-1">
                <span className="break-all">{l.name}</span>
                <span className="shrink-0 text-muted-foreground">{size(l.bytes)}</span>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}

export function HealthPage() {
  const q = useQuery({ queryKey: ['system-health'], queryFn: api.systemHealth, refetchInterval: 30_000 })
  const d = q.data
  return (
    <div tabIndex={0} role="region" aria-label="System health" className="h-full overflow-y-auto outline-none focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:ring-inset">
      <div className="mx-auto max-w-5xl space-y-4 px-4 py-6 md:px-8">
        <PageHeader
          title="System health"
          description="The worker measures the server every minute, backs up the database and files every night and test-restores a backup once a week."
        />
        {q.isPending && <Skeleton className="h-60 w-full" aria-label="Loading system health" />}
        {q.isError && (
          <Alert variant="destructive" role="alert">
            <AlertDescription>
              Could not load system health: {q.error.message}{' '}
              <Button size="sm" variant="outline" onClick={() => void q.refetch()}>
                Try again
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {d && (
          <>
            {d.alerts.length > 0 && (
              <Alert variant="destructive" role="status">
                <AlertTitle>Needs attention</AlertTitle>
                <AlertDescription>
                  <ul aria-label="Health alerts" className="list-disc space-y-1 pl-4">
                    {d.alerts.map((a) => (
                      <li key={a.id}>
                        <span className="font-medium">{a.title}</span> <span className="text-muted-foreground">({ago(a.created_at)})</span>
                        {a.body && <span className="block break-words">{a.body}</span>}
                      </li>
                    ))}
                  </ul>
                </AlertDescription>
              </Alert>
            )}
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <Card size="sm">
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-sm">
                    Worker
                    <Badge className={d.worker_alive ? OK : BAD}>{d.worker_alive ? 'Running' : 'Not running'}</Badge>
                  </CardTitle>
                </CardHeader>
                <CardContent className="text-sm text-muted-foreground">
                  {d.heartbeat_at ? (
                    <>
                      Last heartbeat <When iso={d.heartbeat_at} />
                    </>
                  ) : (
                    'No heartbeat yet.'
                  )}
                </CardContent>
              </Card>
              <StatusCard title="Last backup" ev={d.last_backup} empty="No backup has run yet." />
              <StatusCard title="Last restore test" ev={d.last_restore_test} empty="No restore test has run yet." />
              <DeployCard dep={d.deploy} />
            </div>
            {!d.snapshot ? (
              <p className="text-muted-foreground">
                No measurements yet. The worker writes them every minute once operations are on.
              </p>
            ) : (
              <>
                <p className={`text-sm ${d.snapshot.stale ? 'font-medium text-destructive' : 'text-muted-foreground'}`}>
                  Measured <When iso={d.snapshot.taken_at} />
                  {d.snapshot.stale && ': out of date, the worker has stopped measuring.'}
                </p>
                <SignIn s={d.snapshot} />
                <div className="grid gap-3 md:grid-cols-2">
                  <Resources s={d.snapshot} />
                  <Listeners s={d.snapshot} />
                  <Storage s={d.snapshot} />
                </div>
              </>
            )}
          </>
        )}
      </div>
    </div>
  )
}

import { useQuery } from '@tanstack/react-query'
import { useParams } from '@tanstack/react-router'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api'

const LABEL: Record<string, string> = {
  event: 'Event',
  model_usage: 'Model call (ledger row)',
  provider_quota: 'Provider quota',
  alert: 'Alert',
}

export function EvidencePage() {
  const { kind, recordId } = useParams({ from: '/shell/evidence/$kind/$recordId' })
  const ev = useQuery({ queryKey: ['evidence', kind, recordId], queryFn: () => api.evidence(kind, recordId) })
  return (
    <div className="h-full overflow-y-auto">
    <div className="mx-auto max-w-3xl px-4 py-6 md:px-8">
      <h1 className="text-page">{LABEL[kind] ?? kind}</h1>
      <p className="mb-3 font-mono text-xs break-all text-muted-foreground">{recordId}</p>
      {ev.isPending && <Skeleton className="h-40 w-full" />}
      {ev.isError && (
        <Alert variant="destructive">
          <AlertDescription>Couldn't load this record: {ev.error.message}</AlertDescription>
        </Alert>
      )}
      {ev.data && (
        <dl className="grid grid-cols-[minmax(7rem,auto)_1fr] gap-x-4 gap-y-1.5 rounded-xl border bg-card p-4 text-sm">
          <dt className="text-muted-foreground">created</dt>
          <dd>{ev.data.created_at ? new Date(ev.data.created_at).toLocaleString() : '—'}</dd>
          {Object.entries(ev.data.fields).map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-muted-foreground">{k.replace(/_/g, ' ')}</dt>
              <dd className="min-w-0 font-mono text-xs break-all">
                {v === null || v === undefined ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v)}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
    </div>
  )
}

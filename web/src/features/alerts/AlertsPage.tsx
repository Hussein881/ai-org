import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api'
import { alertsQuery } from './AlertBell'
import { AlertRows } from './AlertList'

export function AlertsPage() {
  const qc = useQueryClient()
  const alerts = useQuery(alertsQuery)
  const unseen = (alerts.data?.items ?? []).filter((a) => !a.read_at).map((a) => a.id)
  const read = useMutation({
    // only what is listed here; never an empty list (the API reads that as "everything")
    mutationFn: (ids: string[]) => api.markRead(ids), // ids fixed at click time
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['alerts'] }),
  })
  return (
    <div className="h-full overflow-y-auto">
    <div className="mx-auto max-w-3xl px-4 py-6 md:px-8">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-page">Alerts</h1>
        <Button variant="outline" size="sm" disabled={unseen.length === 0 || read.isPending} onClick={() => read.mutate(unseen)}>
          Mark all read
        </Button>
      </div>
      <p className="mb-3 text-sm text-muted-foreground">
        Everything here is also mirrored to the Notion AI Org Inbox. If Notion is down, delivery retries on its own.
      </p>
      {read.isError && (
        <Alert variant="destructive" className="mb-3">
          <AlertDescription>Couldn't mark alerts read: {read.error.message}</AlertDescription>
        </Alert>
      )}
      {alerts.isPending && <Skeleton className="h-40 w-full" />}
      {alerts.isError && (
        <Alert variant="destructive">
          <AlertDescription>Couldn't load alerts: {alerts.error.message}</AlertDescription>
        </Alert>
      )}
      {alerts.data?.items.length === 0 && <p className="text-muted-foreground">No alerts yet.</p>}
      {alerts.data && alerts.data.items.length > 0 && <AlertRows items={alerts.data.items} />}
    </div>
    </div>
  )
}

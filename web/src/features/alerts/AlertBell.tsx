import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Bell } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api'
import { AlertRows } from './AlertList'

export const alertsQuery = { queryKey: ['alerts'], queryFn: api.alerts }

export function AlertBell() {
  const qc = useQueryClient()
  const alerts = useQuery(alertsQuery)
  const shown = alerts.data?.items.slice(0, 8) ?? []
  const read = useMutation({
    // only what the founder saw: an alert that arrives meanwhile stays unread
    mutationFn: (ids: string[]) => api.markRead(ids), // ids fixed at click time
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['alerts'] }),
  })
  const unread = alerts.data?.unread ?? 0
  return (
    <Popover>
      <PopoverTrigger
        render={
          <Button variant="ghost" size="sm" className="relative" aria-label={`Alerts, ${unread} unread`}>
            <Bell className="size-4" aria-hidden />
            {unread > 0 && (
              <span className="absolute -top-0.5 -right-0.5 min-w-4 rounded-full bg-status-blocked px-1 text-[10px] leading-4 font-semibold text-background">
                {unread > 99 ? '99+' : unread}
              </span>
            )}
          </Button>
        }
      />
      <PopoverContent align="end" className="w-[min(24rem,calc(100vw-1rem))] p-3">
        <div className="mb-1 flex items-center justify-between">
          <h2 className="text-sm font-semibold">Alerts</h2>
          <Button variant="ghost" size="sm" disabled={!shown.some((a) => !a.read_at) || read.isPending} onClick={() => read.mutate(shown.filter((a) => !a.read_at).map((a) => a.id))}>
            Mark all read
          </Button>
        </div>
        {read.isError && <p className="text-sm text-status-blocked">Couldn't mark read: {read.error.message}</p>}
        {alerts.isPending && <Skeleton className="h-24 w-full" />}
        {alerts.isError && <p className="text-sm text-status-blocked">Couldn't load alerts.</p>}
        {alerts.data?.items.length === 0 && (
          <p className="py-4 text-sm text-muted-foreground">No alerts yet. Briefings and escalations show up here.</p>
        )}
        {alerts.data && alerts.data.items.length > 0 && (
          <div className="max-h-80 overflow-y-auto">
            <AlertRows items={shown} compact />
          </div>
        )}
        <Link to="/alerts" className="mt-2 block text-sm text-muted-foreground hover:text-foreground">
          See all alerts
        </Link>
      </PopoverContent>
    </Popover>
  )
}

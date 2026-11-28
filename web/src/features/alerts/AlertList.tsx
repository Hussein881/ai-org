import { Link } from '@tanstack/react-router'
import { Badge } from '@/components/ui/badge'
import type { AlertItem } from '@/lib/api'

const TONE: Record<string, string> = {
  critical: 'bg-status-blocked/15 text-status-blocked',
  warning: 'bg-status-waiting/20 text-foreground',
  info: 'bg-muted text-muted-foreground',
}

export const when = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' })

export function AlertRows({ items, compact = false }: { items: AlertItem[]; compact?: boolean }) {
  return (
    <ul className="divide-y">
      {items.map((a) => (
        <li key={a.id} className={`flex gap-3 py-2 ${a.read_at ? 'opacity-70' : ''}`}>
          <span
            aria-hidden
            className={`mt-1.5 size-2 shrink-0 rounded-full ${a.read_at ? 'bg-transparent' : 'bg-status-working'}`}
          />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <Link to={a.link} className="truncate text-sm font-medium hover:underline">
                {a.title}
              </Link>
              {a.action_needed && <Badge className="bg-status-founder/15 text-status-founder">Action needed</Badge>}
              {a.severity !== 'info' && <Badge className={TONE[a.severity]}>{a.severity}</Badge>}
            </div>
            {!compact && a.body && <p className="mt-0.5 line-clamp-2 text-sm text-muted-foreground">{a.body}</p>}
            <p className="mt-0.5 text-xs text-muted-foreground">
              {when(a.created_at)} · {a.role}
              {!compact &&
                Object.entries(a.delivery).map(([ch, st]) => (
                  <span key={ch}>
                    {' '}
                    · {ch === 'notion' ? 'Notion' : ch}: {st}
                  </span>
                ))}
            </p>
          </div>
        </li>
      ))}
    </ul>
  )
}

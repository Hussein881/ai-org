import { useQuery } from '@tanstack/react-query'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { api, type ContextUsage } from '@/lib/api'

const KINDS: Record<string, string> = {
  constitution: 'Constitution',
  role_card: 'Role card',
  policy: 'Policies',
  task: 'Task',
  memory: 'Memory and diffs',
  failure: 'QA failures',
  context_pack: 'Repository context',
}

const hit = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v)}%`)
const num = (v: number) => v.toLocaleString('en-US')

function Table({ c }: { c: ContextUsage }) {
  return (
    <>
      <p>
        Cache hit rate: <span className="font-medium tabular-nums">{hit(c.cache_hit_pct)}</span>
      </p>
      <div tabIndex={0} role="group" aria-label="Prompt size by role" className="overflow-x-auto">
        <table className="w-full text-sm">
          <caption className="mb-1 text-left text-xs text-muted-foreground">Last {c.days} days, estimated tokens per call</caption>
          <thead className="text-xs text-muted-foreground">
            <tr>
              <th scope="col" className="py-1 pr-3 text-left font-normal">Role</th>
              <th scope="col" className="py-1 pr-3 text-right font-normal">Calls</th>
              <th scope="col" className="py-1 pr-3 text-right font-normal">Avg prompt</th>
              <th scope="col" className="py-1 pr-3 text-right font-normal">Cache hits</th>
              <th scope="col" className="py-1 text-left font-normal">Top contributors</th>
            </tr>
          </thead>
          <tbody>
            {c.roles.map((r) => (
              <tr key={r.role} className="border-t align-top">
                <th scope="row" className="py-1 pr-3 text-left font-normal">{r.role}</th>
                <td className="py-1 pr-3 text-right tabular-nums">{num(r.calls)}</td>
                <td className="py-1 pr-3 text-right tabular-nums">{num(r.avg_prompt_tokens)}</td>
                <td className="py-1 pr-3 text-right tabular-nums">{hit(r.cache_hit_pct)}</td>
                <td className="py-1">{r.top.map((t) => `${KINDS[t.kind] ?? t.kind} ${num(t.tokens)}`).join(' · ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-muted-foreground">
        {c.calibration
          ? `Sizes are calibrated against the real counts of ${c.calibration_calls} API calls (×${c.calibration}).`
          : 'Sizes are a high-side estimate: no API call has reported real token counts yet.'}
      </p>
    </>
  )
}

export function ContextCard() {
  const q = useQuery({ queryKey: ['usage', 'context'], queryFn: api.contextUsage })
  return (
    <Card role="region" aria-label="Context">
      <CardHeader>
        <CardTitle className="text-sm">Context: what goes into each prompt</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {q.isPending && <Skeleton className="h-24 w-full" aria-label="Loading prompt sizes" />}
        {q.isError && (
          <Alert variant="destructive" role="alert">
            <AlertDescription>
              Could not load prompt sizes: {q.error.message}{' '}
              <Button size="sm" variant="outline" onClick={() => void q.refetch()}>
                Retry
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {q.data &&
          (q.data.roles.length === 0 ? (
            <p className="text-muted-foreground">No model calls in the last {q.data.days} days. Prompt sizes show here after the next one.</p>
          ) : (
            <Table c={q.data} />
          ))}
      </CardContent>
    </Card>
  )
}

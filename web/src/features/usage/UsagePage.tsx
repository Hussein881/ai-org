import { useQuery } from '@tanstack/react-query'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { api, type CosEffectiveness } from '@/lib/api'
import { ContextCard } from './ContextCard'
import { Detail } from './FuelGauges'

type Outcomes = CosEffectiveness['changed_outcomes']

export const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v)}%`)
export const secs = (ms: number | null | undefined) => (ms == null ? '—' : `${(ms / 1000).toFixed(1)} s`)

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-md border p-3">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-lg font-medium tabular-nums">{value}</dd>
      {hint && <dd className="text-xs text-muted-foreground">{hint}</dd>}
    </div>
  )
}

function OutcomeRow({ label, o }: { label: string; o: Outcomes }) {
  return (
    <tr className="border-t">
      <th scope="row" className="py-1 pr-3 text-left font-normal">
        {label}
      </th>
      <td className="py-1 pr-3 text-right tabular-nums">{o.plans}</td>
      <td className="py-1 pr-3 text-right tabular-nums">{pct(o.qa_first_pass_pct)}</td>
      <td className="py-1 pr-3 text-right tabular-nums">{pct(o.failed_steps_pct)}</td>
      <td className="py-1 text-right tabular-nums">{o.corrections}</td>
    </tr>
  )
}

export function CosCard({ m }: { m: CosEffectiveness }) {
  return (
    <Card role="region" aria-label="Chief of Staff effectiveness">
      <CardHeader>
        <CardTitle className="text-sm">Chief of Staff review: is it worth it?</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        {m.plans === 0 ? (
          <p className="text-muted-foreground">No plans yet. Each new plan will show here once the CEO has stamped it.</p>
        ) : (
          <>
            <p>
              {m.reviewed} of {m.plans} plans reviewed by the Chief of Staff
              {m.same_vendor > 0 && ` (${m.same_vendor} by the same-vendor fallback)`}
              {m.not_reviewed > 0 && `; ${m.not_reviewed} stamped by the CEO alone`}.
            </p>
            <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
              <Stat label="Points accepted" value={pct(m.acceptance_pct)} hint={`${m.accepted} of ${m.points}`} />
              <Stat label="Plans changed" value={pct(m.changed_pct)} />
              <Stat label="Added time p50" value={secs(m.added_ms_p50)} />
              <Stat label="Added time p95" value={secs(m.added_ms_p95)} />
              <Stat label="Codex calls" value={String(m.codex_calls)} />
              <Stat label="Your 👍 rate" value={pct(m.thumbs_up_pct)} hint={`${m.thumbs_up} 👍 · ${m.thumbs_down} 👎`} />
            </dl>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <caption className="mb-1 text-left text-xs text-muted-foreground">What happened downstream</caption>
                <thead className="text-xs text-muted-foreground">
                  <tr>
                    <th scope="col" className="py-1 pr-3 text-left font-normal">Reviewed plans</th>
                    <th scope="col" className="py-1 pr-3 text-right font-normal">Plans</th>
                    <th scope="col" className="py-1 pr-3 text-right font-normal">QA first pass</th>
                    <th scope="col" className="py-1 pr-3 text-right font-normal">Failed steps</th>
                    <th scope="col" className="py-1 text-right font-normal">Corrections</th>
                  </tr>
                </thead>
                <tbody>
                  <OutcomeRow label="Changed by the CoS" o={m.changed_outcomes} />
                  <OutcomeRow label="Unchanged" o={m.unchanged_outcomes} />
                </tbody>
              </table>
            </div>
          </>
        )}
        {m.recommendation ? (
          <Alert role="status">
            <AlertTitle>Recommendation</AlertTitle>
            <AlertDescription>{m.recommendation}</AlertDescription>
          </Alert>
        ) : (
          m.plans > 0 && (
            <p className="text-xs text-muted-foreground">
              No recommendation: the weekly review suggests narrowing the Chief of Staff only after 30 reviewed plans with under 15% of
              points accepted and no difference in outcomes.
            </p>
          )
        )}
      </CardContent>
    </Card>
  )
}

function Failed({ what, message, retry }: { what: string; message: string; retry: () => void }) {
  return (
    <Alert variant="destructive" role="alert">
      <AlertDescription>
        Could not load {what}: {message}{' '}
        <Button size="sm" variant="outline" onClick={retry}>
          Retry
        </Button>
      </AlertDescription>
    </Alert>
  )
}

export function UsagePage() {
  const cos = useQuery({ queryKey: ['usage', 'cos'], queryFn: api.cosEffectiveness })
  const fuel = useQuery({ queryKey: ['usage'], queryFn: api.usage, refetchInterval: 60_000 })
  return (
    <div tabIndex={0} role="region" aria-label="Usage" className="h-full overflow-y-auto outline-none focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:ring-inset">
      <div className="mx-auto max-w-5xl space-y-4 px-4 py-6 md:px-8">
        <PageHeader title="Usage" description="How much model quota the organization uses, and whether the Chief of Staff's plan reviews pay for themselves." />
        {cos.isPending && <Skeleton className="h-48 w-full" aria-label="Loading Chief of Staff effectiveness" />}
        {cos.isError && <Failed what="Chief of Staff effectiveness" message={cos.error.message} retry={() => void cos.refetch()} />}
        {cos.data && <CosCard m={cos.data} />}
        <ContextCard />
        <section aria-label="Model quota" className="space-y-2">
          <h2 className="text-sm font-medium">Model quota</h2>
          {fuel.isPending && <Skeleton className="h-32 w-full" aria-label="Loading model quota" />}
          {fuel.isError && <Failed what="model quota" message={fuel.error.message} retry={() => void fuel.refetch()} />}
          {fuel.data && (
            <div className="grid gap-2 md:grid-cols-2">
              {fuel.data.providers.map((p) => (
                <Detail key={p.provider} p={p} />
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { api, type Budgets, type BudgetsOut } from '@/lib/api'

type NumKey = 'max_review_rounds' | 'coder_max_turns' | 'coder_timeout_s' | 'parallel_coders' | 'cos_rounds'

const FIELDS: { key: NumKey; label: string; help: string }[] = [
  { key: 'max_review_rounds', label: 'Max review rounds', help: 'The first QA review plus repair rounds, then the task fails QA.' },
  { key: 'coder_max_turns', label: 'Coder max turns', help: 'Tool turns the coding worker may take in one attempt.' },
  { key: 'coder_timeout_s', label: 'Coder timeout (seconds)', help: 'How long one coding attempt may run.' },
  { key: 'parallel_coders', label: 'Parallel agents', help: 'Agent tasks that may run at the same time (free memory is still checked).' },
  { key: 'cos_rounds', label: 'Chief of Staff deliberation rounds', help: 'Used by plan deliberation (coming in a later step).' },
]

function BudgetsForm({ current }: { current: BudgetsOut }) {
  const qc = useQueryClient()
  const [b, setB] = useState<Budgets>(current.budgets)
  const [touched, setTouched] = useState(false)
  const save = useMutation({
    mutationFn: () => api.saveBudgets(b),
    onSuccess: (v) => {
      qc.setQueryData(['settings', 'budgets'], v)
      setTouched(false)
    },
  })
  const overrides = b.route_overrides ?? {}
  const outOfRange = FIELDS.some(({ key }) => {
    const lim = current.limits[key]
    const v = b[key]
    return lim && (typeof v !== 'number' || Number.isNaN(v) || v < lim.min || v > lim.max)
  })
  const routes = Object.entries(current.route_options)
  return (
    <section aria-labelledby="budgets-h" className="rounded-xl border bg-card p-4">
      <h2 id="budgets-h" className="font-semibold">Budgets</h2>
      <p className="mb-3 text-sm text-muted-foreground">
        Limits the pipeline and the model gateway read at each call; a change applies to the next call, no restart.
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate()
        }}
        className="grid gap-4"
      >
        <div className="grid gap-3 sm:grid-cols-2">
          {FIELDS.map(({ key, label, help }) => {
            const lim = current.limits[key]
            const v = b[key]
            const bad = lim && (typeof v !== 'number' || Number.isNaN(v) || v < lim.min || v > lim.max)
            return (
              <div key={key} className="grid gap-1.5">
                <Label htmlFor={`budget-${key}`}>{label}</Label>
                <Input
                  id={`budget-${key}`}
                  type="number"
                  inputMode="numeric"
                  min={lim?.min}
                  max={lim?.max}
                  value={Number.isNaN(v) ? '' : (v ?? '')}
                  aria-invalid={bad || undefined}
                  aria-describedby={`budget-${key}-help`}
                  onChange={(e) => {
                    setTouched(true)
                    setB({ ...b, [key]: e.target.value === '' ? Number.NaN : Number(e.target.value) })
                  }}
                />
                <p id={`budget-${key}-help`} className={`text-xs ${bad ? 'text-status-blocked' : 'text-muted-foreground'}`}>
                  {help} {lim ? `${lim.min} to ${lim.max}, default ${lim.default}.` : ''}
                </p>
              </div>
            )
          })}
        </div>
        <div>
          <h3 className="mb-1 text-sm font-semibold">Model route overrides</h3>
          <p className="mb-2 text-xs text-muted-foreground">
            Pick which model a role tries first. Only models already in that role's route in model_policy.yaml are offered;
            the others stay as fallbacks. Pinned routes (planning, Board) have no choice and are not listed.
          </p>
          {routes.length === 0 && <p className="text-sm text-muted-foreground">No route has a choice.</p>}
          <div className="grid gap-3 sm:grid-cols-2">
            {routes.map(([route, entries]) => (
              <div key={route} className="grid gap-1.5">
                <Label htmlFor={`route-${route}`}>{route}</Label>
                <select
                  id={`route-${route}`}
                  className="h-9 rounded-md border border-input bg-transparent px-3 text-sm max-md:h-10"
                  value={overrides[route] ?? ''}
                  onChange={(e) => {
                    setTouched(true)
                    const next = { ...overrides }
                    if (e.target.value) next[route] = e.target.value
                    else delete next[route]
                    setB({ ...b, route_overrides: next })
                  }}
                >
                  <option value="">Default order ({entries[0]} first)</option>
                  {entries.map((en) => (
                    <option key={en} value={en}>
                      {en}
                    </option>
                  ))}
                </select>
              </div>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={!touched || outOfRange || save.isPending}>
            {save.isPending ? 'Saving…' : 'Save budgets'}
          </Button>
          {touched && (
            <Button
              type="button"
              variant="ghost"
              onClick={() => {
                setB(current.budgets)
                setTouched(false)
              }}
            >
              Discard changes
            </Button>
          )}
          <span role="status" className="text-sm text-muted-foreground">
            {save.isSuccess && !touched ? 'Saved.' : outOfRange ? 'A value is out of range.' : ''}
          </span>
        </div>
        {save.isError && (
          <Alert variant="destructive">
            <AlertDescription>Not saved: {save.error.message}</AlertDescription>
          </Alert>
        )}
      </form>
    </section>
  )
}

export function BudgetsTab() {
  const q = useQuery({ queryKey: ['settings', 'budgets'], queryFn: api.budgets })
  if (q.isPending) return <Skeleton className="h-80 w-full" />
  if (q.isError)
    return (
      <Alert variant="destructive">
        <AlertDescription>Couldn't load the budgets: {q.error.message}</AlertDescription>
      </Alert>
    )
  return <BudgetsForm current={q.data} />
}

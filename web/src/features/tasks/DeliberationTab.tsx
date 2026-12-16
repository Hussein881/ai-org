import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ThumbsDown, ThumbsUp } from 'lucide-react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { api, type Deliberation, type PointRating } from '@/lib/api'
import { callLabel, planFieldChanges, ratingKey, reviewLine, stepDiff, type StepChange } from './deliberation'

const SEVERITY: Record<string, string> = {
  blocker: 'bg-status-blocked/15 text-status-blocked',
  major: 'bg-status-waiting/20 text-foreground',
  minor: 'bg-muted text-muted-foreground',
}
const MARK: Record<string, string> = {
  accepted: 'bg-status-ok/20 text-foreground',
  rejected: 'bg-status-blocked/15 text-status-blocked',
  unanswered: 'bg-status-waiting/20 text-foreground',
}
const CHANGE: Record<StepChange['kind'], { label: string; cls: string }> = {
  added: { label: 'added', cls: 'border-l-status-ok' },
  removed: { label: 'removed', cls: 'border-l-status-blocked' },
  changed: { label: 'changed', cls: 'border-l-status-waiting' },
  same: { label: 'unchanged', cls: 'border-l-border' },
}

function StepRow({ c }: { c: StepChange }) {
  const step = c.kind === 'removed' ? c.before : c.after
  const { label, cls } = CHANGE[c.kind]
  return (
    <li className={`border-l-4 py-1 pl-3 ${cls}`}>
      <p className="flex flex-wrap items-baseline gap-x-2 text-sm">
        <span className={`font-medium ${c.kind === 'removed' ? 'line-through text-muted-foreground' : ''}`}>{step.title}</span>
        <span className="text-xs text-muted-foreground">
          {label}
          {c.kind === 'changed' && `: ${c.fields.join(', ')}`} · {step.assignee}
        </span>
      </p>
      {c.kind === 'changed' && c.before.assignee !== c.after.assignee && (
        <p className="text-xs text-muted-foreground">owner was {c.before.assignee}</p>
      )}
    </li>
  )
}

function RateButtons({ d, round, point }: { d: Deliberation; round: number; point: number }) {
  const qc = useQueryClient()
  const current = d.ratings[ratingKey(round, point)] ?? null
  const m = useMutation({
    mutationFn: (r: PointRating | null) => api.ratePoint(d.id, round, point, r),
    onSuccess: (next) => qc.setQueryData(['deliberation', d.request_task_id], next),
  })
  const toggle = (r: PointRating) => m.mutate(current === r ? null : r)
  return (
    <span className="inline-flex items-center gap-1">
      <Button
        variant={current === 'up' ? 'secondary' : 'ghost'}
        size="icon-sm"
        aria-pressed={current === 'up'}
        aria-label={`Point ${point}: helpful`}
        disabled={m.isPending}
        onClick={() => toggle('up')}
      >
        <ThumbsUp aria-hidden />
      </Button>
      <Button
        variant={current === 'down' ? 'secondary' : 'ghost'}
        size="icon-sm"
        aria-pressed={current === 'down'}
        aria-label={`Point ${point}: not helpful`}
        disabled={m.isPending}
        onClick={() => toggle('down')}
      >
        <ThumbsDown aria-hidden />
      </Button>
      {m.isError && (
        <span role="alert" className="text-xs text-destructive">
          Could not save: {m.error.message}
        </span>
      )}
    </span>
  )
}

export function DeliberationTab({ d }: { d: Deliberation }) {
  const diff = stepDiff(d.draft, d.final)
  const fields = planFieldChanges(d.draft, d.final)
  const markOf = new Map(d.marks.map((m) => [ratingKey(m.round, m.point), m]))
  const multiRound = d.rounds > 1
  return (
    <div className="space-y-5">
      <p className="text-sm" data-testid="deliberation-status">
        {reviewLine(d)}
        {d.added_ms > 0 && <span className="text-muted-foreground"> Added {(d.added_ms / 1000).toFixed(1)} s.</span>}
      </p>

      <section aria-label="Plan changes">
        <h2 className="mb-2 text-sm font-medium">Plan: draft → final</h2>
        {fields.length > 0 && (
          <ul className="mb-2 space-y-0.5 text-sm">
            {fields.map((f) => (
              <li key={f.field}>
                <span className="font-medium">{f.field}</span>: <span className="text-muted-foreground line-through">{f.before}</span> → {f.after}
              </li>
            ))}
          </ul>
        )}
        <ol className="space-y-1">
          {diff.map((c) => (
            <StepRow key={`${c.kind}-${c.key}`} c={c} />
          ))}
        </ol>
      </section>

      <section aria-label="Chief of Staff points">
        <h2 className="mb-2 text-sm font-medium">Chief of Staff points</h2>
        {d.critique.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {d.status === 'reviewed' ? 'The Chief of Staff raised no points.' : 'No critique: the plan was not reviewed.'}
          </p>
        ) : (
          <ol className="space-y-3">
            {d.critique.map((p) => {
              const mark = markOf.get(ratingKey(p.round, p.point))
              return (
                <li key={ratingKey(p.round, p.point)} className="rounded-md border p-3" aria-label={`Point ${p.point}`}>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium">
                      {multiRound && `Round ${p.round} · `}Point {p.point}
                    </span>
                    <Badge className={SEVERITY[p.severity]}>{p.severity}</Badge>
                    {mark ? (
                      <Badge className={MARK[mark.mark]}>{mark.mark}</Badge>
                    ) : (
                      <Badge className={MARK.unanswered}>unanswered</Badge>
                    )}
                    <span className="ml-auto">
                      <RateButtons d={d} round={p.round} point={p.point} />
                    </span>
                  </div>
                  {p.step && <p className="mt-1 text-xs text-muted-foreground">Step: {p.step}</p>}
                  <p className="mt-1 text-sm">{p.issue}</p>
                  <p className="mt-1 text-sm text-muted-foreground">Suggestion: {p.suggestion}</p>
                  {mark?.reason && <p className="mt-1 text-sm">CEO: {mark.reason}</p>}
                </li>
              )
            })}
          </ol>
        )}
      </section>

      <section aria-label="Model calls">
        <h2 className="mb-2 text-sm font-medium">Model calls</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-muted-foreground">
              <tr>
                <th className="py-1 pr-3 font-normal">Step</th>
                <th className="py-1 pr-3 font-normal">Model</th>
                <th className="py-1 pr-3 text-right font-normal">Time</th>
                <th className="py-1 pr-3 text-right font-normal">Tokens in / out</th>
                <th className="py-1 font-normal">Result</th>
              </tr>
            </thead>
            <tbody>
              {d.calls.map((c, i) => (
                <tr key={i} className="border-t">
                  <td className="py-1 pr-3">
                    {callLabel(c.step)}
                    {multiRound && c.round > 0 && ` (round ${c.round})`}
                  </td>
                  <td className="py-1 pr-3 font-mono text-xs">{c.provider ? `${c.provider}:${c.model ?? ''}` : '—'}</td>
                  <td className="whitespace-nowrap py-1 pr-3 text-right tabular-nums">{(c.ms / 1000).toFixed(1)} s</td>
                  <td className="py-1 pr-3 text-right tabular-nums">
                    {c.tokens_in ?? '—'} / {c.tokens_out ?? '—'}
                  </td>
                  <td className="py-1">{c.ok ? (c.readable === false ? 'unreadable' : 'ok') : 'failed'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}

export function DeliberationError({ message }: { message: string }) {
  return (
    <Alert variant="destructive" role="alert">
      <AlertDescription>Could not load the deliberation: {message}</AlertDescription>
    </Alert>
  )
}

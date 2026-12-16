import type { RunSegment, RunTimeline } from '@/lib/api'
import { span } from '@/features/activity/describe'

const TONE: Record<string, string> = {
  code: 'bg-status-working',
  review: 'bg-status-founder',
  question: 'bg-status-waiting',
  answer: 'bg-status-waiting',
}
const FAILED = 'bg-status-blocked'

/** What a model call was for, in the founder's words. */
export function stageName(s: Pick<RunSegment, 'role' | 'purpose'>): string {
  if (s.purpose === 'code') return 'coding'
  if (s.purpose === 'review') return s.role === 'qa' ? 'QA review' : 'review'
  if (s.purpose === 'question') return 'question'
  if (s.purpose === 'answer') return 'answer'
  return s.purpose === 'default' || s.purpose === 'work' ? 'work' : s.purpose
}

export function tokensText(s: Pick<RunSegment, 'input_tokens' | 'output_tokens'>): string {
  if (s.input_tokens == null && s.output_tokens == null) return 'tokens not reported'
  return `${s.input_tokens ?? '?'} in / ${s.output_tokens ?? '?'} out`
}

/** Widths in percent, proportional to each call's time with a floor so short calls stay visible. */
export function widths(ms: (number | null)[]): number[] {
  const t = ms.map((m) => Math.max(m ?? 0, 1))
  const sum = t.reduce((a, b) => a + b, 0)
  const raw = t.map((v) => Math.max((v / sum) * 100, 4))
  const total = raw.reduce((a, b) => a + b, 0)
  return raw.map((v) => (v / total) * 100)
}

export function RunStrip({ run }: { run: RunTimeline }) {
  const dur = run.finished_at ? Date.parse(run.finished_at) - Date.parse(run.started_at) : null
  const w = widths(run.segments.map((s) => s.latency_ms))
  return (
    <li className="space-y-1.5" data-testid="run-strip">
      <p className="text-sm">
        <span className="font-medium">Run {run.attempt}</span>{' '}
        <span className="text-muted-foreground">
          {run.status}
          {dur !== null && ` · ${span(dur)}`}
        </span>
      </p>
      {run.segments.length === 0 ? (
        <p className="text-xs text-muted-foreground">No model calls in this run.</p>
      ) : (
        <>
          <div aria-hidden className="flex h-3 w-full gap-0.5 overflow-hidden rounded">
            {run.segments.map((s, i) => (
              <span key={i} style={{ width: `${w[i]}%` }} className={s.outcome === 'ok' ? (TONE[s.purpose] ?? 'bg-primary/60') : FAILED} />
            ))}
          </div>
          <ul className="space-y-0.5 text-xs text-muted-foreground">
            {run.segments.map((s, i) => (
              <li key={i}>
                {stageName(s)} · {s.role} · {s.latency_ms != null ? span(s.latency_ms) : 'time not recorded'} · {tokensText(s)}
                {s.outcome !== 'ok' && ` · ${s.outcome.replace(/_/g, ' ')}`}
              </li>
            ))}
          </ul>
        </>
      )}
    </li>
  )
}

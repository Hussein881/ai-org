import type { OrgEvent } from '@/lib/api'

export type Output =
  | { kind: 'model'; text: string; by: string }
  | { kind: 'fallback'; text: string; by: string }
  | { kind: 'echo'; text: string }

const str = (v: unknown): string | null => (typeof v === 'string' ? v : null)

/** What the task's latest run produced (its last `run.output` event), or null if nothing yet. */
export function taskOutput(events: Pick<OrgEvent, 'kind' | 'payload'>[]): Output | null {
  const last = [...events].reverse().find((e) => e.kind === 'run.output')
  if (!last) return null
  const p = last.payload
  const reply = str(p.reply)
  if (reply !== null) {
    const by = [str(p.provider), str(p.model)].filter(Boolean).join(' / ')
    return { kind: p.source === 'fallback' ? 'fallback' : 'model', text: reply, by }
  }
  const echo = str(p.echo)
  return echo !== null ? { kind: 'echo', text: echo } : null
}

const NOTE: Record<Output['kind'], string> = {
  model: 'Written by the model',
  fallback: 'The model gave no usable text; this is a placeholder',
  echo: 'No model reply (live replies are off or no model is connected), so this step only repeated its title and did no work',
}

/** The task's result on its page: the model's reply, or a plain note that no model did the work. */
export function TaskOutput({ events }: { events: Pick<OrgEvent, 'kind' | 'payload'>[] }) {
  const out = taskOutput(events)
  if (!out) return null
  return (
    <section aria-labelledby="task-output" className="rounded-md border p-3">
      <h2 id="task-output" className="mb-1 text-sm font-medium">
        Output
      </h2>
      <p className="whitespace-pre-wrap break-words text-sm">{out.text}</p>
      <p className="mt-2 text-xs text-muted-foreground">
        {NOTE[out.kind]}
        {out.kind !== 'echo' && out.by ? ` · ${out.by}` : ''}
      </p>
    </section>
  )
}

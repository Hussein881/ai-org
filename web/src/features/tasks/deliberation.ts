import type { Deliberation, PlanBody } from '@/lib/api'

type Step = PlanBody['tasks'][number]
export type StepChange =
  | { kind: 'added'; key: string; after: Step }
  | { kind: 'removed'; key: string; before: Step }
  | { kind: 'changed'; key: string; before: Step; after: Step; fields: string[] }
  | { kind: 'same'; key: string; after: Step }

const FIELDS = ['title', 'description', 'assignee', 'depends_on'] as const
const FIELD_LABEL: Record<(typeof FIELDS)[number], string> = { title: 'title', description: 'description', assignee: 'owner', depends_on: 'depends on' }

function sameValue(a: Step[keyof Step], b: Step[keyof Step]): boolean {
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((x, i) => x === b[i])
  return a === b
}

/** Steps of the final plan compared with the draft, matched by key: final order first, then removed draft steps. */
export function stepDiff(draft: PlanBody, final: PlanBody): StepChange[] {
  const before = new Map(draft.tasks.map((t) => [t.key, t]))
  const finalKeys = new Set(final.tasks.map((t) => t.key))
  const out = final.tasks.map((after): StepChange => {
    const prev = before.get(after.key)
    if (!prev) return { kind: 'added', key: after.key, after }
    const fields = FIELDS.filter((f) => !sameValue(prev[f], after[f])).map((f) => FIELD_LABEL[f])
    return fields.length ? { kind: 'changed', key: after.key, before: prev, after, fields } : { kind: 'same', key: after.key, after }
  })
  for (const t of draft.tasks) if (!finalKeys.has(t.key)) out.push({ kind: 'removed', key: t.key, before: t })
  return out
}

/** Plan-level fields (summary, risk, change kind) that differ between draft and final. */
export function planFieldChanges(draft: PlanBody, final: PlanBody): { field: string; before: string; after: string }[] {
  const pairs: [string, string, string][] = [
    ['summary', draft.summary, final.summary],
    ['risk', draft.risk, final.risk],
    ['change', draft.change, final.change],
  ]
  return pairs.filter(([, a, b]) => a !== b).map(([field, before, after]) => ({ field, before, after }))
}

/** One line saying who reviewed the plan, or why nobody did. */
export function reviewLine(d: Pick<Deliberation, 'status' | 'reason' | 'cos_vendor' | 'rounds' | 'changed'>): string {
  if (d.status === 'not_reviewed') {
    const why: Record<string, string> = {
      quota: 'its model quota was used up',
      timeout: 'it did not answer within 120 s',
      unavailable: 'its model was unavailable',
      unreadable: 'its reply could not be read',
      cancelled: 'the task was stopped',
    }
    return `Not reviewed by the Chief of Staff: ${why[d.reason ?? ''] ?? 'no reason recorded'}. The CEO stamped the plan alone.`
  }
  const who = d.cos_vendor === 'codex' ? 'the Chief of Staff (Codex)' : 'the Chief of Staff (same-vendor fallback: Claude)'
  const rounds = d.rounds === 1 ? '1 round' : `${d.rounds} rounds`
  return `Reviewed by ${who}, ${rounds}. ${d.changed ? 'The plan changed.' : 'The plan did not change.'}`
}

export const ratingKey = (round: number, point: number) => `${round}.${point}`

const STEP_LABEL: Record<string, string> = { draft: 'CEO draft', critique: 'Chief of Staff critique', final: 'CEO final', final_retry: 'CEO final (retry)' }
export const callLabel = (step: string) => STEP_LABEL[step] ?? step

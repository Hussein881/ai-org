import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from '@tanstack/react-router'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import { api, type OrgEvent } from '@/lib/api'
import { stepsOf } from '@/lib/events'
import { EngineeringSection } from './EngineeringSection'
import { RunStrip } from './RunStrip'
import { displayStatus, taskNote } from './note'
import { TaskOutput } from './TaskOutput'
import { statusLabel } from './TasksPage'

const SHOWN_STEPS = 30

/** The latest tool steps of this task's model calls (kept out of the event timeline: there can be hundreds). */
function ToolSteps({ events }: { events: OrgEvent[] }) {
  const all = events.filter((e) => e.kind === 'run.step').flatMap((e) => stepsOf(e.payload).map((s) => `${e.actor} · ${s}`))
  if (!all.length) return null
  const shown = all.slice(-SHOWN_STEPS)
  return (
    <section aria-label="Tool steps">
      <h2 className="mb-2 text-sm font-medium">Tool steps</h2>
      <ol className="space-y-0.5 border-l pl-4 font-mono text-xs">
        {shown.map((s, i) => (
          <li key={i} className="break-words">{s}</li>
        ))}
      </ol>
      {all.length > shown.length && <p className="mt-1 text-xs text-muted-foreground">Showing the last {shown.length} of {all.length} steps. The Activity page has them all.</p>}
    </section>
  )
}

export function TaskDetailPage() {
  const { taskId } = useParams({ from: '/shell/tasks/$taskId' })
  const q = useQuery({ queryKey: ['task', taskId], queryFn: () => api.task(taskId) })
  return (
    <div className="h-full overflow-y-auto">
    <div className="mx-auto max-w-5xl space-y-4 px-4 py-6 md:px-8">
      <Link to="/tasks" className="text-sm text-primary underline-offset-4 hover:underline">Back to tasks</Link>
      {q.isPending && <Skeleton className="h-40 w-full" />}
      {q.isError && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>Could not load this task: {q.error.message}</AlertDescription>
        </Alert>
      )}
      {q.data && (
        <>
          <div>
            <h1 className="text-page">{q.data.title}</h1>
            <p className="mt-1 flex items-center gap-2 text-sm text-muted-foreground">
              <Badge>{statusLabel(displayStatus(q.data))}</Badge> assigned to {q.data.assignee}
              {(q.data.plan_approval === 'headless' || q.data.plan_approval === 'risk_gated') && (
                <Badge className="bg-muted text-muted-foreground" title="The plan was approved by the autonomy setting, without a Board review or your approval">
                  auto-approved ({q.data.plan_approval === 'headless' ? 'headless' : 'risk gated'})
                </Badge>
              )}
            </p>
            {taskNote(q.data) && <p className="mt-1 text-sm text-muted-foreground">{taskNote(q.data)}</p>}
            {q.data.description && <p className="mt-2 text-sm">{q.data.description}</p>}
          </div>
          <TaskOutput events={q.data.events} />
          {q.data.engineering && <EngineeringSection eng={q.data.engineering} status={q.data.status} />}
          {q.data.runs.length > 0 && (
            <section aria-label="Runs">
              <h2 className="mb-2 text-sm font-medium">Runs</h2>
              <ol className="space-y-3">
                {q.data.runs.map((r) => (
                  <RunStrip key={r.id} run={r} />
                ))}
              </ol>
            </section>
          )}
          <ToolSteps events={q.data.events} />
          <section aria-label="Timeline">
            <h2 className="mb-2 text-sm font-medium">Timeline</h2>
            <ol className="space-y-1 border-l pl-4 text-sm">
              {q.data.events.filter((e) => e.kind !== 'run.step').map((e) => (
                <li key={e.seq}>
                  <span className="font-medium">{e.kind}</span>{' '}
                  <span className="text-muted-foreground">
                    {e.actor} · {new Date(e.created_at).toLocaleTimeString()}
                  </span>
                </li>
              ))}
            </ol>
          </section>
        </>
      )}
    </div>
    </div>
  )
}

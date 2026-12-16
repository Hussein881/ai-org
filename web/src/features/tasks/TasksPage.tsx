import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { PageHeader } from '@/components/PageHeader'
import { ago, exact } from '@/lib/time'
import { Search } from 'lucide-react'
import { api, type Task } from '@/lib/api'
import { displayStatus, taskNote } from './note'

const COLUMNS: { title: string; statuses: string[] }[] = [
  { title: 'Ready', statuses: ['draft', 'ready'] },
  { title: 'Running', statuses: ['running', 'verifying'] },
  { title: 'Needs attention', statuses: ['blocked', 'awaiting_approval', 'awaiting_info', 'failed_qa', 'failed_execution'] },
  { title: 'Done', statuses: ['completed', 'cancelled'] },
]

export const statusLabel = (s: string) => s.replace(/_/g, ' ')
export const DONE_LIMIT = 20

export type TaskFilter = { q: string; assignee: string; status: string }
export const ALL = 'all'

/** Title search (case-insensitive) plus exact assignee/status filters; 'all' matches anything. */
export function filterTasks(tasks: Task[], f: TaskFilter): Task[] {
  const q = f.q.trim().toLowerCase()
  return tasks.filter(
    (t) =>
      (!q || t.title.toLowerCase().includes(q)) &&
      (f.assignee === ALL || t.assignee === f.assignee) &&
      (f.status === ALL || displayStatus(t) === f.status),
  )
}

/** Column items, most recently updated first; Done is capped unless showAll. */
export function columnItems(tasks: Task[], statuses: string[], cap: number | null): { items: Task[]; hidden: number } {
  const all = tasks.filter((t) => statuses.includes(displayStatus(t))).sort((a, b) => b.updated_at.localeCompare(a.updated_at))
  return cap === null || all.length <= cap ? { items: all, hidden: 0 } : { items: all.slice(0, cap), hidden: all.length - cap }
}

const options = (values: string[], allLabel: string, label: (v: string) => string = (v) => v) => [
  { value: ALL, label: allLabel },
  ...[...new Set(values)].sort().map((v) => ({ value: v, label: label(v) })),
]

function FilterSelect({ id, label, value, onChange, items }: {
  id: string
  label: string
  value: string
  onChange: (v: string) => void
  items: { value: string; label: string }[]
}) {
  return (
    <Select items={items} value={value} onValueChange={(v) => onChange((v as string | null) ?? ALL)}>
      <SelectTrigger id={id} aria-label={label} className="min-w-36">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {items.map((i) => (
          <SelectItem key={i.value} value={i.value}>{i.label}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

function TaskForm() {
  const qc = useQueryClient()
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [repoId, setRepoId] = useState('')
  const repos = useQuery({ queryKey: ['repos'], queryFn: api.repos })
  const create = useMutation({
    mutationFn: () => api.createTask(title.trim(), description, repoId || null),
    onSuccess: () => {
      setTitle('')
      setDescription('')
      void qc.invalidateQueries({ queryKey: ['tasks'] })
    },
  })
  return (
    <form
      className="grid gap-3 rounded-xl border bg-card p-4 md:grid-cols-[1fr_1fr_12rem_auto] md:items-end"
      onSubmit={(e) => {
        e.preventDefault()
        create.mutate()
      }}
    >
      <div className="space-y-2">
        <Label htmlFor="task-title">Task</Label>
        <Input id="task-title" required maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="What should the CEO get done?" />
      </div>
      <div className="space-y-2">
        <Label htmlFor="task-desc">Details (optional)</Label>
        <Input id="task-desc" value={description} onChange={(e) => setDescription(e.target.value)} />
      </div>
      <div className="space-y-2">
        <Label htmlFor="task-repo">Repository</Label>
        <select
          id="task-repo"
          className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm max-md:h-10"
          value={repoId}
          aria-describedby={repos.isError ? 'task-repo-err' : undefined}
          onChange={(e) => setRepoId(e.target.value)}
        >
          <option value="">Test repository (toy)</option>
          {repos.data
            ?.filter((r) => r.enabled)
            .map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
        </select>
        {repos.isError && (
          <p id="task-repo-err" className="text-xs text-status-blocked">
            Couldn't load repositories.
          </p>
        )}
      </div>
      <Button type="submit" disabled={create.isPending || !title.trim()}>
        {create.isPending ? 'Assigning…' : 'Assign to CEO'}
      </Button>
      {create.isError && (
        <Alert variant="destructive" role="alert" className="md:col-span-4">
          <AlertDescription>{create.error.message}</AlertDescription>
        </Alert>
      )}
    </form>
  )
}

function TaskCard({ task }: { task: Task }) {
  const note = taskNote(task)
  return (
    <li>
      <Link to="/tasks/$taskId" params={{ taskId: task.id }} className="block rounded-lg border bg-card p-3 hover:border-primary/60 focus-visible:outline-2 focus-visible:outline-ring">
        <span className="font-medium break-words">{task.title}</span>
        <span className="mt-1.5 flex items-center gap-2 text-xs text-muted-foreground">
          <Badge variant="secondary">{statusLabel(displayStatus(task))}</Badge>
          <span className="truncate">{task.assignee}</span>
          <time dateTime={task.updated_at} title={`Updated ${exact(task.updated_at)}`} className="ml-auto shrink-0 tabular-nums">
            {ago(task.updated_at)}
          </time>
        </span>
        {note && <span className="mt-1 block text-xs text-muted-foreground">{note}</span>}
      </Link>
    </li>
  )
}

export function TasksPage() {
  const tasks = useQuery({ queryKey: ['tasks'], queryFn: api.tasks })
  const [f, setF] = useState<TaskFilter>({ q: '', assignee: ALL, status: ALL })
  const [showAllDone, setShowAllDone] = useState(false)
  const shown = tasks.data ? filterTasks(tasks.data, f) : []
  const filtering = f.q.trim() !== '' || f.assignee !== ALL || f.status !== ALL
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-7xl space-y-5 px-4 py-6 md:px-8">
        <PageHeader title="Tasks" description="Assign work to the CEO and follow it across the board." />
        <TaskForm />
        {tasks.isPending && <Skeleton className="h-40 w-full" />}
        {tasks.isError && (
          <Alert variant="destructive" role="alert">
            <AlertDescription>
              Could not load tasks: {tasks.error.message}{' '}
              <Button size="sm" variant="outline" onClick={() => void tasks.refetch()}>Try again</Button>
            </AlertDescription>
          </Alert>
        )}
        {tasks.data && tasks.data.length === 0 && (
          <p className="text-muted-foreground">No tasks yet. Assign one to the CEO above and watch it move across the board.</p>
        )}
        {tasks.data && tasks.data.length > 0 && (
          <>
            <div role="search" aria-label="Filter tasks" className="flex flex-wrap items-center gap-2">
              <div className="relative w-full sm:w-64">
                <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                  type="search"
                  aria-label="Search tasks by title"
                  placeholder="Search tasks"
                  className="pl-8"
                  value={f.q}
                  onChange={(e) => setF({ ...f, q: e.target.value })}
                />
              </div>
              <FilterSelect
                id="filter-assignee"
                label="Assignee"
                value={f.assignee}
                onChange={(assignee) => setF({ ...f, assignee })}
                items={options(tasks.data.map((t) => t.assignee), 'All assignees')}
              />
              <FilterSelect
                id="filter-status"
                label="Status"
                value={f.status}
                onChange={(status) => setF({ ...f, status })}
                items={options(tasks.data.map(displayStatus), 'All statuses', statusLabel)}
              />
              {filtering && (
                <Button variant="ghost" size="sm" onClick={() => setF({ q: '', assignee: ALL, status: ALL })}>
                  Clear filters
                </Button>
              )}
              <p className="text-xs text-muted-foreground sm:ml-auto" aria-live="polite">
                {filtering ? `${shown.length} of ${tasks.data.length} tasks` : `${tasks.data.length} tasks`}
              </p>
            </div>
            {filtering && shown.length === 0 ? (
              <p className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">No tasks match these filters.</p>
            ) : (
              <div className="grid gap-5 md:grid-cols-4">
                {COLUMNS.map((col) => {
                  const done = col.title === 'Done'
                  const { items, hidden } = columnItems(shown, col.statuses, done && !showAllDone ? DONE_LIMIT : null)
                  return (
                    <section key={col.title} aria-label={col.title} className={items.length === 0 ? 'max-md:hidden' : ''}>
                      <h2 className="mb-2 flex items-baseline gap-1.5 text-section">
                        {col.title} <span className="text-sm font-normal text-muted-foreground tabular-nums">{items.length + hidden}</span>
                      </h2>
                      {items.length === 0 ? (
                        <p className="rounded-lg border border-dashed px-3 py-4 text-center text-xs text-muted-foreground">Nothing here</p>
                      ) : (
                        <ul className="space-y-2">{items.map((t) => <TaskCard key={t.id} task={t} />)}</ul>
                      )}
                      {done && (hidden > 0 || showAllDone) && (
                        <Button variant="ghost" size="sm" className="mt-2 w-full" onClick={() => setShowAllDone(!showAllDone)}>
                          {showAllDone ? `Show the latest ${DONE_LIMIT}` : `Show all ${items.length + hidden}`}
                        </Button>
                      )}
                    </section>
                  )
                })}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}

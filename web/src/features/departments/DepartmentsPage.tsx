import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState, type FormEvent } from 'react'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { api, type Department, type DepartmentIn } from '@/lib/api'
import { ago, exact } from '@/lib/time'

export const departmentsQuery = { queryKey: ['departments'], queryFn: () => api.departments() }

const DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
const FREQUENCY = [
  { value: 'manual', label: 'Only when I ask' },
  { value: 'daily', label: 'Every day' },
  { value: 'weekly', label: 'Every week' },
  { value: 'monthly', label: 'Every month' },
]

export type RoleForm = { name: string; summary: string }
export type Form = {
  slug: string
  name: string
  purpose: string
  roles: RoleForm[]
  sources: string
  frequency: string
  day: string
  time: string
  briefing_title: string
  budget: string
  backlog_ref: string
}

export const emptyForm = (): Form => ({
  slug: '',
  name: '',
  purpose: '',
  roles: [{ name: '', summary: '' }],
  sources: '',
  frequency: 'manual',
  day: 'mon',
  time: '07:00',
  briefing_title: '',
  budget: '0',
  backlog_ref: '',
})

export function scheduleText(f: Pick<Form, 'frequency' | 'day' | 'time'>): string {
  if (f.frequency === 'manual') return 'manual'
  if (f.frequency === 'weekly') return `weekly ${f.day} ${f.time} UTC`
  return `${f.frequency} ${f.time} UTC`
}

/** The short name is the department's id: lowercase letters, digits and single hyphens. */
export const slugFrom = (name: string) =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 31)
    .replace(/-+$/, '')

export function toProposal(f: Form): DepartmentIn {
  return {
    slug: f.slug.trim(),
    name: f.name.trim(),
    purpose: f.purpose.trim(),
    roles: f.roles.map((r) => ({ name: r.name.trim(), summary: r.summary.trim() })),
    sources: f.sources
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean),
    schedule: scheduleText(f),
    briefing_title: f.briefing_title.trim(),
    budget_usd_month: Number(f.budget),
    backlog_ref: f.backlog_ref.trim() || null,
  }
}

const SELECT = 'h-9 rounded-md border border-input bg-transparent px-3 text-sm max-md:h-10'

function ProposalForm({ onDone }: { onDone: () => void }) {
  const qc = useQueryClient()
  const [f, setF] = useState<Form>(emptyForm)
  const [slugEdited, setSlugEdited] = useState(false)
  const set = (patch: Partial<Form>) => setF((cur) => ({ ...cur, ...patch }))
  const setRole = (i: number, patch: Partial<RoleForm>) =>
    set({ roles: f.roles.map((r, j) => (j === i ? { ...r, ...patch } : r)) })
  const send = useMutation({
    mutationFn: () => api.proposeDepartment(toProposal(f)),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['departments'] })
      void qc.invalidateQueries({ queryKey: ['approvals'] })
    },
  })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    send.mutate()
  }
  if (send.isSuccess)
    return (
      <Alert role="status">
        <AlertDescription>
          Sent for your approval. Nothing is added to the org chart until you approve it in{' '}
          <Link to="/approvals" className="underline underline-offset-4">
            Approvals
          </Link>
          .{' '}
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              send.reset()
              setF(emptyForm())
              setSlugEdited(false)
              onDone()
            }}
          >
            Done
          </Button>
        </AlertDescription>
      </Alert>
    )
  return (
    <form onSubmit={submit} aria-label="Add department or project" className="space-y-4 rounded-xl border bg-card p-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="grid gap-1.5">
          <Label htmlFor="dep-name">Name</Label>
          <Input
            id="dep-name"
            required
            minLength={2}
            maxLength={80}
            value={f.name}
            onChange={(e) => set({ name: e.target.value, ...(slugEdited ? {} : { slug: slugFrom(e.target.value) }) })}
            placeholder="Consulting Intelligence"
          />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="dep-slug">Short name (id)</Label>
          <Input
            id="dep-slug"
            required
            minLength={3}
            maxLength={31}
            pattern="[a-z][a-z0-9\-]*[a-z0-9]"
            value={f.slug}
            onChange={(e) => {
              setSlugEdited(true)
              set({ slug: e.target.value })
            }}
            placeholder="consulting"
          />
        </div>
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="dep-purpose">What it is for</Label>
        <Textarea id="dep-purpose" required minLength={10} maxLength={1000} value={f.purpose} onChange={(e) => set({ purpose: e.target.value })} />
      </div>

      <fieldset className="space-y-3">
        <legend className="text-sm font-medium">Roles (the first one leads the department and reports to the CEO)</legend>
        {f.roles.map((r, i) => (
          <div key={i} className="grid gap-3 rounded-lg border p-3 sm:grid-cols-[1fr_2fr_auto]">
            <div className="grid gap-1.5">
              <Label htmlFor={`role-name-${i}`}>{i === 0 ? 'Lead role name' : `Role ${i + 1} name`}</Label>
              <Input id={`role-name-${i}`} required minLength={2} maxLength={60} value={r.name} onChange={(e) => setRole(i, { name: e.target.value })} />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor={`role-summary-${i}`}>{i === 0 ? 'Lead role summary' : `Role ${i + 1} summary`}</Label>
              <Input id={`role-summary-${i}`} required minLength={5} maxLength={300} value={r.summary} onChange={(e) => setRole(i, { summary: e.target.value })} />
            </div>
            {i > 0 && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="self-end max-md:h-10"
                aria-label={`Remove role ${i + 1}`}
                onClick={() => set({ roles: f.roles.filter((_, j) => j !== i) })}
              >
                Remove
              </Button>
            )}
          </div>
        ))}
        {f.roles.length < 6 && (
          <Button type="button" variant="outline" size="sm" className="max-md:h-10" onClick={() => set({ roles: [...f.roles, { name: '', summary: '' }] })}>
            Add a role
          </Button>
        )}
      </fieldset>

      <div className="grid gap-1.5">
        <Label htmlFor="dep-sources">Sources it may read (one https address per line)</Label>
        <Textarea id="dep-sources" value={f.sources} onChange={(e) => set({ sources: e.target.value })} placeholder="https://example.org/feed.xml" />
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <div className="grid gap-1.5">
          <Label htmlFor="dep-frequency">Runs</Label>
          <select id="dep-frequency" className={SELECT} value={f.frequency} onChange={(e) => set({ frequency: e.target.value })}>
            {FREQUENCY.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>
        {f.frequency === 'weekly' && (
          <div className="grid gap-1.5">
            <Label htmlFor="dep-day">On</Label>
            <select id="dep-day" className={SELECT} value={f.day} onChange={(e) => set({ day: e.target.value })}>
              {DAYS.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </select>
          </div>
        )}
        {f.frequency !== 'manual' && (
          <div className="grid gap-1.5">
            <Label htmlFor="dep-time">At (UTC)</Label>
            <Input id="dep-time" type="time" required value={f.time} onChange={(e) => set({ time: e.target.value })} />
          </div>
        )}
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <div className="grid gap-1.5">
          <Label htmlFor="dep-briefing">Briefing section title</Label>
          <Input id="dep-briefing" required minLength={2} maxLength={80} value={f.briefing_title} onChange={(e) => set({ briefing_title: e.target.value })} />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="dep-budget">Budget (US$ per month, 0 to 1000)</Label>
          <Input id="dep-budget" type="number" required min={0} max={1000} step={1} value={f.budget} onChange={(e) => set({ budget: e.target.value })} />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="dep-ref">Backlog entry (optional, like P2)</Label>
          <Input id="dep-ref" pattern="P[0-9]{1,2}" value={f.backlog_ref} onChange={(e) => set({ backlog_ref: e.target.value })} />
        </div>
      </div>

      {send.isError && (
        <p role="alert" className="text-sm text-destructive break-words">
          {send.error.message}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" className="max-md:h-10" disabled={send.isPending}>
          {send.isPending ? 'Sending…' : 'Send for approval'}
        </Button>
        <p className="text-xs text-muted-foreground">Nothing runs and nothing appears on the org chart until you approve it.</p>
      </div>
    </form>
  )
}

const STATUS: Record<string, { label: string; tone: string }> = {
  proposed: { label: 'Waiting for your approval', tone: 'bg-status-founder/15 text-foreground' },
  approved: { label: 'Registered, not active yet', tone: 'bg-status-waiting/20 text-foreground' },
  rejected: { label: 'Rejected', tone: 'bg-muted text-muted-foreground' },
}

function BuildSlice({ text }: { text: string }) {
  const [copied, setCopied] = useState<'yes' | 'no' | null>(null)
  const copy = () => {
    navigator.clipboard.writeText(text).then(
      () => setCopied('yes'),
      () => setCopied('no'),
    )
  }
  return (
    <section>
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-medium">Build slice, ready to paste into docs/TASKS.md</h3>
        <Button size="sm" variant="outline" className="max-md:h-10" onClick={copy}>
          Copy
        </Button>
        <span role="status" className="text-xs text-muted-foreground">
          {copied === 'yes' ? 'Copied' : copied === 'no' ? 'Could not copy: select the text instead' : ''}
        </span>
      </div>
      <pre tabIndex={0} aria-label="Build slice" className="overflow-x-auto rounded-md border bg-muted/40 p-2 text-xs whitespace-pre-wrap break-words">
        {text}
      </pre>
      <p className="mt-1 text-xs text-muted-foreground">
        The dashboard never edits the build repo. Add this to the queue yourself, or ask a Claude session to.
      </p>
    </section>
  )
}

function DepartmentCard({ d }: { d: Department }) {
  const s = STATUS[d.status] ?? STATUS.proposed!
  const headingId = `dept-${d.id}`
  return (
    <li>
      <article aria-labelledby={headingId} className="space-y-3 rounded-xl border bg-card p-4">
        <header className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <Badge className={s.tone}>{s.label}</Badge>
            {d.backlog_ref && <Badge variant="outline">backlog {d.backlog_ref}</Badge>}
            <time dateTime={d.created_at} title={exact(d.created_at)} className="ml-auto text-xs text-muted-foreground">
              {ago(d.created_at)}
            </time>
          </div>
          <h2 id={headingId} className="text-section break-words">
            {d.name}
          </h2>
          <p className="text-sm break-words">{d.purpose}</p>
        </header>
        <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
          <div>
            <dt className="inline text-muted-foreground">Runs: </dt>
            <dd className="inline">{d.schedule}</dd>
          </div>
          <div>
            <dt className="inline text-muted-foreground">Budget: </dt>
            <dd className="inline">${d.budget_usd_month} per month</dd>
          </div>
          <div>
            <dt className="inline text-muted-foreground">Briefing section: </dt>
            <dd className="inline">{d.briefing_title}</dd>
          </div>
          <div>
            <dt className="inline text-muted-foreground">Roles: </dt>
            <dd className="inline break-words">{d.roles.map((r) => String(r.name)).join(', ')}</dd>
          </div>
        </dl>
        {d.sources.length > 0 && (
          <ul className="list-disc space-y-0.5 pl-5 text-xs break-all text-muted-foreground" aria-label="Sources">
            {d.sources.map((u) => (
              <li key={u}>{u}</li>
            ))}
          </ul>
        )}
        {d.status === 'proposed' && (
          <p className="text-sm">
            <Link to="/approvals" className="underline underline-offset-4">
              Decide in Approvals
            </Link>
          </p>
        )}
        {d.status === 'approved' && (
          <p className="text-sm text-muted-foreground">
            Its cards are on the{' '}
            <Link to="/org" className="underline underline-offset-4">
              org chart
            </Link>
            . It cannot run, and its briefing section stays empty, until its build slice ships.
          </p>
        )}
        {d.build_slice && <BuildSlice text={d.build_slice} />}
      </article>
    </li>
  )
}

export function DepartmentsPage() {
  const q = useQuery(departmentsQuery)
  const [adding, setAdding] = useState(false)
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-5xl space-y-4 px-4 py-6 md:px-8">
        <PageHeader
          title="Departments and projects"
          description="Propose a new department or project. After you approve it, its cards appear on the org chart, but it stays inactive until its own build slice ships."
          actions={
            !adding && (
              <Button size="sm" className="max-md:h-10" onClick={() => setAdding(true)}>
                Add department or project
              </Button>
            )
          }
        />
        {adding && <ProposalForm onDone={() => setAdding(false)} />}
        {q.isPending && <Skeleton className="h-40 w-full" aria-label="Loading departments" />}
        {q.isError && (
          <Alert variant="destructive" role="alert">
            <AlertDescription>
              Could not load departments: {q.error.message}{' '}
              <Button size="sm" variant="outline" onClick={() => void q.refetch()}>
                Try again
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {q.data?.length === 0 && !adding && (
          <p className="text-muted-foreground">No departments or projects yet. Use “Add department or project” to propose one.</p>
        )}
        {q.data && q.data.length > 0 && (
          <ul className="space-y-3">
            {q.data.map((d) => (
              <DepartmentCard key={d.id} d={d} />
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

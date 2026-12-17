import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowRight, ChevronDown, FilePen, FilePlus, GitCommitHorizontal, MessagesSquare, ShieldCheck } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { DeliberationError, DeliberationTab } from '@/features/tasks/DeliberationTab'
import { statusLabel } from '@/features/tasks/TasksPage'
import { api, type CodeChange, type FileTouch, type PlanItem, type Role, type RoleWorkspace, type WorkItem, type WorkspaceMessage } from '@/lib/api'
import { ago, exact } from '@/lib/time'
import { DiffView } from './DiffView'
import { Expandable } from './Expandable'
import { RoleCardBody, type CardInfo } from './RoleCard'
import { TransactionLog } from './TransactionLog'

/** What the Plans tab is called on each planning role's panel, and how it introduces a plan. */
export const PLAN_TAB: Record<string, { tab: string; exchange: string; empty: string }> = {
  ceo: { tab: 'Plans', exchange: "the Chief of Staff's feedback and the CEO's answers", empty: 'The CEO has not written a plan yet.' },
  'chief-of-staff': { tab: 'Feedback', exchange: "my feedback and the CEO's answers", empty: 'No plan has been reviewed yet.' },
  'board-advisor': { tab: 'Verdicts', exchange: "the Chief of Staff's feedback and the CEO's answers", empty: 'No plan has been judged yet.' },
}

const STATUS_TONE: Record<string, string> = {
  done: 'bg-status-ok/15 text-foreground',
  approved: 'bg-status-ok/15 text-foreground',
  merged: 'bg-status-ok/15 text-foreground',
  running: 'bg-status-working/15 text-foreground',
  verifying: 'bg-status-working/15 text-foreground',
  failed: 'bg-status-blocked/15 text-foreground',
  rejected: 'bg-status-blocked/15 text-foreground',
  invalid: 'bg-status-blocked/15 text-foreground',
}
const tone = (s: string) => STATUS_TONE[s] ?? 'bg-muted text-muted-foreground'

function Pill({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium capitalize ${className}`}>{children}</span>
}

function Section({ title, count, children }: { title: string; count?: number; children: ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="flex items-baseline gap-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
        {title}
        {count !== undefined && <span className="tabular-nums font-normal normal-case">{count}</span>}
      </h3>
      {children}
    </section>
  )
}

function Empty({ children }: { children: ReactNode }) {
  return <p className="rounded-lg border border-dashed p-4 text-center text-sm text-muted-foreground">{children}</p>
}

const TaskLink = ({ id, children }: { id: string; children: ReactNode }) => (
  <Link to="/tasks/$taskId" params={{ taskId: id }} className="underline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-ring">
    {children}
  </Link>
)

function WorkRow({ t, name }: { t: WorkItem; name: (s: string) => string }) {
  return (
    <li className="rounded-lg border bg-card p-3">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="min-w-0 flex-1 text-sm font-medium">{t.hidden ? <span className="italic text-muted-foreground">{t.title}</span> : <TaskLink id={t.id}>{t.title}</TaskLink>}</span>
        <Pill className={tone(t.status)}>{statusLabel(t.status)}</Pill>
      </div>
      <p className="mt-0.5 text-xs text-muted-foreground">
        {t.kind.replace(/_/g, ' ')} · from {name(t.from_role)} · <time title={exact(t.updated_at)}>{ago(t.updated_at)}</time>
      </p>
      {t.output && <Expandable text={t.output} className="mt-2 rounded-md bg-muted/50 px-2.5 py-1.5 text-[13px]" />}
    </li>
  )
}

function Overview({ ws, name }: { ws: RoleWorkspace; name: (s: string) => string }) {
  return (
    <Section title="Recent work" count={ws.tasks.length}>
      {ws.tasks.length === 0 ? (
        <Empty>No tasks yet.</Empty>
      ) : (
        <ul className="space-y-2">
          {ws.tasks.map((t) => (
            <WorkRow key={t.id} t={t} name={name} />
          ))}
        </ul>
      )}
    </Section>
  )
}

/** The CEO ↔ Chief of Staff exchange behind a plan, loaded when opened. */
function Exchange({ requestId }: { requestId: string }) {
  const q = useQuery({ queryKey: ['deliberation', requestId], queryFn: () => api.deliberation(requestId) })
  if (q.isPending) return <Skeleton className="h-24 w-full" />
  if (q.isError) return <DeliberationError message={q.error.message} />
  if (!q.data) return <p className="text-sm text-muted-foreground">This plan was made without a Chief of Staff review.</p>
  return <DeliberationTab d={q.data} />
}

function PlanCard({ p, slug, name }: { p: PlanItem; slug: string; name: (s: string) => string }) {
  const [open, setOpen] = useState(false)
  const [steps, setSteps] = useState(false)
  const words = PLAN_TAB[slug] ?? PLAN_TAB.ceo!
  const id = `plan-${p.id}`
  return (
    <li className="rounded-xl border bg-card p-3.5 shadow-xs">
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold">{p.hidden ? <span className="italic text-muted-foreground">{p.title}</span> : <TaskLink id={p.request_task_id}>{p.title}</TaskLink>}</p>
          <p className="text-xs text-muted-foreground">
            <time title={exact(p.created_at)}>{ago(p.created_at)}</time>
            {p.risk && ` · ${p.risk} risk`}
            {p.approval_mode && ` · ${p.approval_mode === 'founder' ? 'founder decides' : p.approval_mode.replace(/_/g, ' ')}`}
          </p>
        </div>
        <Pill className={tone(p.status)}>{statusLabel(p.status)}</Pill>
      </div>
      {!p.hidden && <Expandable text={p.summary} className="mt-2 text-[13px]" />}
      <div className="mt-2.5 flex flex-wrap gap-1.5 text-[11px]">
        {p.cos ? (
          <span className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5" title={p.cos.vendor ? `Reviewer: ${p.cos.vendor}` : undefined}>
            <MessagesSquare aria-hidden className="size-3 text-primary" />
            {p.cos.status === 'reviewed' ? (
              <>
                Chief of Staff: {p.cos.points} {p.cos.points === 1 ? 'point' : 'points'} · {p.cos.accepted} accepted · {p.cos.rejected} rejected
                {p.cos.changed && ' · plan changed'}
              </>
            ) : (
              <>Not reviewed{p.cos.reason ? ` (${p.cos.reason})` : ''}</>
            )}
          </span>
        ) : (
          <span className="rounded-full border px-2 py-0.5 text-muted-foreground">No Chief of Staff review</span>
        )}
        {p.board_verdict && (
          <span className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5">
            <ShieldCheck aria-hidden className="size-3 text-primary" />
            Board: {p.board_verdict}
          </span>
        )}
      </div>
      {p.board_rationale && slug === 'board-advisor' && <Expandable text={p.board_rationale} lines={2} className="mt-2 border-l-2 pl-2.5 text-[13px] text-muted-foreground" />}
      {p.steps.length > 0 && (
        <div className="mt-2.5">
          <button type="button" aria-expanded={steps} onClick={() => setSteps((s) => !s)} className="inline-flex items-center gap-1 text-xs font-medium hover:underline focus-visible:outline-2 focus-visible:outline-ring">
            <ChevronDown aria-hidden className={`size-3.5 transition-transform ${steps ? '' : '-rotate-90'}`} />
            Steps ({p.steps.length})
          </button>
          {steps && (
            <ol className="mt-1.5 list-decimal space-y-1 pl-6 text-[13px]">
              {p.steps.map((s, i) => (
                <li key={i}>
                  {s.title} <span className="text-xs text-muted-foreground">· {name(s.assignee)}</span>
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
      {!p.hidden && p.cos && (
        <div className="mt-2.5 border-t pt-2.5">
          <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen((o) => !o)} className="inline-flex items-center gap-1 text-xs font-semibold text-primary hover:underline focus-visible:outline-2 focus-visible:outline-ring">
            <ChevronDown aria-hidden className={`size-3.5 transition-transform ${open ? '' : '-rotate-90'}`} />
            {open ? 'Hide' : 'Show'} {words.exchange}
          </button>
          {open && (
            <div id={id} className="mt-2">
              <Exchange requestId={p.request_task_id} />
            </div>
          )}
        </div>
      )}
    </li>
  )
}

function Plans({ ws, slug, name }: { ws: RoleWorkspace; slug: string; name: (s: string) => string }) {
  const words = PLAN_TAB[slug] ?? PLAN_TAB.ceo!
  if (!ws.plans.length) return <Empty>{words.empty}</Empty>
  return (
    <ul className="space-y-3">
      {ws.plans.map((p) => (
        <PlanCard key={p.id} p={p} slug={slug} name={name} />
      ))}
    </ul>
  )
}

function FileRow({ f }: { f: FileTouch }) {
  const Icon = f.action === 'created' ? FilePlus : FilePen
  return (
    <li className="flex items-start gap-2.5 px-3 py-2">
      <Icon aria-hidden className={`mt-0.5 size-4 shrink-0 ${f.action === 'created' ? 'text-status-ok' : 'text-primary'}`} />
      <div className="min-w-0 flex-1">
        <p className="font-mono text-[12.5px] break-all">{f.path}</p>
        <p className="text-xs text-muted-foreground">
          {f.action}
          {f.times > 1 && ` · ${f.times} writes`} · <time title={exact(f.at)}>{ago(f.at)}</time>
          {f.task_id && f.task_title && (
            <>
              {' · '}
              <TaskLink id={f.task_id}>{f.task_title}</TaskLink>
            </>
          )}
        </p>
      </div>
    </li>
  )
}

function ChangeCard({ c }: { c: CodeChange }) {
  const [open, setOpen] = useState(false)
  const added = c.files.reduce((n, f) => n + f.added, 0)
  const removed = c.files.reduce((n, f) => n + f.removed, 0)
  return (
    <li className="rounded-xl border bg-card p-3.5">
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold">
            <TaskLink id={c.task_id}>{c.task_title}</TaskLink>
          </p>
          <p className="flex flex-wrap items-center gap-x-1.5 text-xs text-muted-foreground">
            <GitCommitHorizontal aria-hidden className="size-3.5" />
            {c.commit_sha ? <code>{c.commit_sha.slice(0, 8)}</code> : 'no commit'} · <code>{c.branch}</code> · QA round {c.round} ·{' '}
            <time title={exact(c.created_at)}>{ago(c.created_at)}</time>
          </p>
        </div>
        <Pill className={c.verdict === 'pass' ? tone('done') : tone('failed')}>QA {c.verdict}</Pill>
      </div>
      <ul className="mt-2 space-y-0.5 text-[12.5px]" aria-label="Files changed">
        {c.files.map((f) => (
          <li key={f.path} className="flex items-center gap-2">
            <span className="min-w-0 flex-1 truncate font-mono" title={f.path}>
              {f.path}
            </span>
            <span className="shrink-0 tabular-nums font-medium text-diff-add">+{f.added}</span>
            <span className="shrink-0 tabular-nums font-medium text-diff-del">−{f.removed}</span>
          </li>
        ))}
      </ul>
      {c.diff && (
        <div className="mt-2">
          <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="inline-flex items-center gap-1 text-xs font-semibold text-primary hover:underline focus-visible:outline-2 focus-visible:outline-ring">
            <ChevronDown aria-hidden className={`size-3.5 transition-transform ${open ? '' : '-rotate-90'}`} />
            {open ? 'Hide' : 'View'} the diff (+{added} −{removed})
          </button>
          {open && (
            <div className="mt-2 space-y-1">
              <DiffView diff={c.diff} label={`Diff of ${c.task_title}`} />
              {c.truncated && <p className="text-xs text-muted-foreground">Cut short; open the task for the rest.</p>}
            </div>
          )}
        </div>
      )}
    </li>
  )
}

function Files({ ws }: { ws: RoleWorkspace }) {
  if (!ws.files.length && !ws.changes.length)
    return <Empty>No files written yet.{ws.hidden_items > 0 && ` ${ws.hidden_items} secret ${ws.hidden_items === 1 ? 'task is' : 'tasks are'} left out.`}</Empty>
  return (
    <div className="space-y-5">
      {ws.changes.length > 0 && (
        <Section title="Code changes" count={ws.changes.length}>
          <ul className="space-y-2.5">
            {ws.changes.map((c) => (
              <ChangeCard key={`${c.task_id}-${c.round}`} c={c} />
            ))}
          </ul>
        </Section>
      )}
      {ws.files.length > 0 && (
        <Section title="Files written" count={ws.files.length}>
          <ul className="divide-y rounded-xl border bg-card">
            {ws.files.map((f) => (
              <FileRow key={f.path} f={f} />
            ))}
          </ul>
        </Section>
      )}
      {ws.hidden_items > 0 && (
        <p className="text-xs text-muted-foreground">
          {ws.hidden_items} secret {ws.hidden_items === 1 ? 'task is' : 'tasks are'} left out.
        </p>
      )}
    </div>
  )
}

function MessageRow({ m, slug, name }: { m: WorkspaceMessage; slug: string; name: (s: string) => string }) {
  const out = m.sender === slug
  return (
    <li className={`rounded-lg border p-3 ${m.escalation ? 'border-status-blocked' : ''} ${out ? 'bg-card' : 'bg-muted/40'}`}>
      <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        <span className="font-medium text-foreground">{name(m.sender)}</span>
        <ArrowRight aria-label="to" className="size-3" />
        <span className="font-medium text-foreground">{name(m.recipient)}</span>· {m.purpose.replace(/_/g, ' ')} · <time title={exact(m.created_at)}>{ago(m.created_at)}</time>
        {m.escalation && <Pill className="bg-status-blocked/15 text-foreground">Escalation</Pill>}
      </p>
      <Expandable text={m.body || '(no text)'} className={`mt-1 text-[13px] ${m.hidden ? 'italic text-muted-foreground' : ''}`} />
    </li>
  )
}

function Messages({ ws, slug, name }: { ws: RoleWorkspace; slug: string; name: (s: string) => string }) {
  if (!ws.messages.length) return <Empty>No messages yet.</Empty>
  return (
    <ul className="space-y-2">
      {ws.messages.map((m) => (
        <MessageRow key={m.id} m={m} slug={slug} name={name} />
      ))}
    </ul>
  )
}

function About({ slug }: { slug: string }) {
  const q = useQuery({ queryKey: ['role', slug], queryFn: () => api.role(slug) })
  if (q.isPending) return <Skeleton className="h-24 w-full" />
  if (q.isError)
    return (
      <Alert variant="destructive">
        <AlertDescription>Could not load this role: {q.error.message}</AlertDescription>
      </Alert>
    )
  return (
    <div className="space-y-4">
      {q.data.summary && <p className="text-sm">{q.data.summary}</p>}
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
        <dt className="text-muted-foreground">Model</dt>
        <dd>
          {q.data.model} · {q.data.provider}
        </dd>
        <dt className="text-muted-foreground">Route</dt>
        <dd>{q.data.route}</dd>
        <dt className="text-muted-foreground">Calls today</dt>
        <dd className="tabular-nums">{q.data.calls_today}</dd>
        <dt className="text-muted-foreground">Reports to</dt>
        <dd>{q.data.reports_to}</dd>
        <dt className="text-muted-foreground">Department</dt>
        <dd className="capitalize">{q.data.department}</dd>
        <dt className="text-muted-foreground">Card version</dt>
        <dd>v{q.data.version}</dd>
      </dl>
      <Section title="Responsibilities (role card)">
        <ul className="list-disc space-y-1 pl-5 text-sm">
          {q.data.responsibilities.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      </Section>
    </div>
  )
}

/** A role's workspace (S25): its live state on top, then what it did, decided, wrote and said, and
 *  every transaction behind it. Opens from a card on the org chart. */
export function RoleDrawer({ slug, role, info, onClose }: { slug: string | null; role?: Role; info?: CardInfo; onClose: () => void }) {
  const roles = useQuery({ queryKey: ['roles'], queryFn: api.roles })
  const name = (s: string) => (s === 'founder' ? 'Founder' : (roles.data?.find((r) => r.slug === s)?.name ?? s))
  const ws = useQuery({ queryKey: ['workspace', slug], queryFn: () => api.workspace(slug!), enabled: !!slug })
  const plans = slug ? PLAN_TAB[slug] : undefined
  const count = (n: number | undefined) => (n ? <span className="ml-1 rounded-full bg-muted px-1.5 text-[10.5px] tabular-nums text-muted-foreground group-data-active/tab:bg-background">{n}</span> : null)
  const data = ws.data
  return (
    <Sheet open={!!slug} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="gap-0 overflow-y-auto data-[side=right]:w-full data-[side=right]:sm:max-w-2xl" data-testid="role-panel">
        <SheetHeader className="border-b pb-3">
          <SheetTitle className="sr-only">{role?.name ?? 'Role'}</SheetTitle>
          <SheetDescription className="sr-only">What this role is doing, its plans, files, messages and log</SheetDescription>
          {role ? <div className="pr-8">{<RoleCardBody role={role} info={info} full />}</div> : <Skeleton className="h-14 w-full" />}
        </SheetHeader>
        <div className="px-4 pt-3 pb-8">
          <Tabs defaultValue={plans ? 'plans' : 'work'} key={slug}>
            <TabsList className="max-w-full overflow-x-auto">
              <TabsTrigger value="work" className="group/tab">Work{count(data?.tasks.length)}</TabsTrigger>
              {plans && (
                <TabsTrigger value="plans" className="group/tab">
                  {plans.tab}
                  {count(data?.plans.length)}
                </TabsTrigger>
              )}
              <TabsTrigger value="files" className="group/tab">Files{count((data?.files.length ?? 0) + (data?.changes.length ?? 0))}</TabsTrigger>
              <TabsTrigger value="messages" className="group/tab">Messages{count(data?.messages.length)}</TabsTrigger>
              <TabsTrigger value="log">Log</TabsTrigger>
              <TabsTrigger value="about">About</TabsTrigger>
            </TabsList>
            {(['work', 'plans', 'files', 'messages'] as const).map((tab) => (
              <TabsContent key={tab} value={tab} className="mt-3">
                {ws.isPending && <Skeleton className="h-32 w-full" />}
                {ws.isError && (
                  <Alert variant="destructive">
                    <AlertDescription>Could not load this role's work: {ws.error.message}</AlertDescription>
                  </Alert>
                )}
                {data && slug && tab === 'work' && <Overview ws={data} name={name} />}
                {data && slug && tab === 'plans' && <Plans ws={data} slug={slug} name={name} />}
                {data && slug && tab === 'files' && <Files ws={data} />}
                {data && slug && tab === 'messages' && <Messages ws={data} slug={slug} name={name} />}
              </TabsContent>
            ))}
            <TabsContent value="log" className="mt-3">
              {slug && <TransactionLog role={slug} className="rounded-xl border bg-card" />}
            </TabsContent>
            <TabsContent value="about" className="mt-3">
              {slug && <About slug={slug} />}
            </TabsContent>
          </Tabs>
        </div>
      </SheetContent>
    </Sheet>
  )
}

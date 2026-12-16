import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription } from '@/components/ui/alert'
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { departmentsQuery } from '@/features/departments/DepartmentsPage'
import { CorrectButton } from '@/features/corrections/CorrectButton'
import { api, type Approval, type ApprovalState } from '@/lib/api'
import { ago, exact } from '@/lib/time'
import { approvalsQuery } from './query'

const VERDICT: Record<string, string> = {
  agree: 'agrees',
  prefer_alternative: 'prefers another approach',
  strong_disagreement: 'strongly disagrees',
  unavailable: 'could not review this',
}

// a plan the Board never reviewed can only be rejected (the API refuses the approval too)
const REVIEWED = ['agree', 'prefer_alternative', 'strong_disagreement']

const RISK_TONE: Record<string, string> = {
  high: 'bg-status-blocked/15 text-foreground',
  medium: 'bg-status-waiting/20 text-foreground',
  low: 'bg-muted text-muted-foreground',
}

const DECIDED_LIMIT = 100 // matches app/api/approvals.py

type Choice = 'approve' | 'reject'

const count = (n: number) => `${n} ${n === 1 ? 'task' : 'tasks'}`

function Decide({ approval }: { approval: Approval }) {
  const qc = useQueryClient()
  const [choice, setChoice] = useState<Choice | null>(null)
  const [reason, setReason] = useState('')
  const refresh = () => {
    for (const queryKey of [['approvals'], ['alerts'], ['tasks'], ['departments'], ['roles']])
      void qc.invalidateQueries({ queryKey })
  }
  const decide = useMutation({
    mutationFn: (decision: Choice) => api.decideApproval(approval.id, decision, reason.trim()),
    onSuccess: () => {
      setChoice(null)
      refresh()
    },
  })
  const close = () => {
    setChoice(null)
    setReason('') // text typed for a rejection must never be saved as an approval's reason
    if (decide.isError) refresh() // it may have been decided elsewhere
    decide.reset()
  }
  const rejecting = choice === 'reject'
  const { plan } = approval
  const noun = plan ? 'plan' : 'proposal' // a weekly-review proposal has no plan
  const tasks = plan ? count(plan.tasks.length) : ''
  const reviewed = plan ? REVIEWED.includes(plan.board_verdict ?? '') : true
  const approveText = plan
    ? `Its ${tasks} will be released to run.`
    : approval.kind === 'lesson'
    ? 'This line is added to what the coder and QA read before working in this repository.'
    : approval.department_id
      ? 'Its role cards are added to the org chart and you get a build slice to paste. The department stays inactive and cannot run until that slice ships.'
    : approval.constitution_line
      ? 'This adds the line to your Constitution, which every agent reads. Edit or undo it in Settings.'
      : approval.policy
      ? `This writes a new version of the ${approval.policy} policy. You can revert it on the Policies page.`
      : 'Nothing changes by itself: this only records that you accepted the advice.'
  return (
    <div className="flex flex-wrap gap-2">
      {reviewed && (
        <Button size="sm" className="max-md:h-10" onClick={() => setChoice('approve')} aria-label={`Approve: ${approval.title}`}>
          Approve
        </Button>
      )}
      <Button size="sm" variant="outline" className="max-md:h-10" onClick={() => setChoice('reject')} aria-label={`Reject: ${approval.title}`}>
        Reject
      </Button>
      <AlertDialog open={choice !== null} onOpenChange={(next) => !next && close()}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {rejecting ? `Reject this ${noun}?` : plan ? "Approve the CEO's plan?" : 'Approve this proposal?'}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {rejecting
                ? plan
                  ? `Its ${tasks} will be cancelled and the plan cannot be approved later.`
                  : 'Nothing changes and it cannot be approved later.'
                : approveText}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <div className="space-y-2">
            <Label htmlFor={`reason-${approval.id}`}>{rejecting ? 'Reason (required)' : 'Reason (optional)'}</Label>
            <Textarea id={`reason-${approval.id}`} maxLength={1000} required={rejecting} value={reason} onChange={(e) => setReason(e.target.value)} />
            {decide.isError && (
              <p role="alert" className="text-sm text-destructive">
                {decide.error.message}
              </p>
            )}
          </div>
          <AlertDialogFooter>
            <AlertDialogCancel>Go back</AlertDialogCancel>
            <Button
              variant={rejecting ? 'destructive' : 'default'}
              disabled={decide.isPending || (rejecting && !reason.trim())}
              onClick={() => choice && decide.mutate(choice)}
            >
              {decide.isPending ? 'Saving…' : rejecting ? `Reject ${noun}` : `Approve ${noun}`}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}

function Outcome({ approval }: { approval: Approval }) {
  return (
    <p className="text-sm">
      <span className="font-medium">{approval.status === 'approved' ? 'Approved' : 'Rejected'}</span>
      {approval.decided_by && <span className="break-words text-muted-foreground"> by {approval.decided_by}</span>}
      {approval.decided_at && (
        <time dateTime={approval.decided_at} title={exact(approval.decided_at)} className="text-muted-foreground">
          {' '}
          · {ago(approval.decided_at)}
        </time>
      )}
      {approval.reason && <span className="mt-1 block break-words">Reason: {approval.reason}</span>}
    </p>
  )
}

/** What a department registration would add: roles, sources, schedule, budget. */
function DepartmentDetails({ id }: { id: string }) {
  const q = useQuery(departmentsQuery)
  const d = q.data?.find((x) => x.id === id)
  if (q.isPending) return <Skeleton className="h-16 w-full" aria-label="Loading the proposal" />
  if (!d) return <p className="text-sm text-muted-foreground">The proposal's details could not be loaded.</p>
  return (
    <section className="space-y-2 rounded-lg border p-3 text-sm">
      <h3 className="font-medium">If you approve</h3>
      <ul className="list-disc space-y-0.5 pl-5">
        {d.roles.map((r) => (
          <li key={String(r.id)} className="break-words">
            {String(r.name)} <span className="text-muted-foreground">(reports to {String(r.reports_to)}): {String(r.summary)}</span>
          </li>
        ))}
      </ul>
      <p className="break-words text-muted-foreground">
        Runs: {d.schedule} · budget ${d.budget_usd_month}/month · briefing section “{d.briefing_title}”
      </p>
      {d.sources.length > 0 && <p className="text-xs break-all text-muted-foreground">Sources: {d.sources.join(', ')}</p>}
    </section>
  )
}

/** A weekly-review proposal: advice, optionally with the policy change it would make. */
function ProposalCard({ approval }: { approval: Approval }) {
  const headingId = `approval-${approval.id}`
  return (
    <li>
      <article aria-labelledby={headingId} className="space-y-4 rounded-xl border bg-card p-4">
        <header className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <Badge className="bg-status-founder/15 text-foreground">
              {approval.kind === 'lesson' ? 'Coder lesson' : approval.department_id ? 'New department or project' : approval.review_id ? 'Weekly review proposal' : 'From your correction'}
            </Badge>
            {approval.policy && <Badge variant="outline">changes the {approval.policy} policy</Badge>}
            <time dateTime={approval.created_at} title={exact(approval.created_at)} className="ml-auto text-xs text-muted-foreground">
              {ago(approval.created_at)}
            </time>
          </div>
          <h2 id={headingId} className="text-section break-words">
            {approval.title}
          </h2>
        </header>
        <p className="text-sm break-words whitespace-pre-line">{approval.summary}</p>
        {approval.department_id && <DepartmentDetails id={approval.department_id} />}
        {approval.constitution_line && (
          <section>
            <h3 className="mb-1 text-sm font-medium">Line added to your Constitution if you approve</h3>
            <p className="rounded-md border bg-muted/40 p-2 text-sm break-words">{approval.constitution_line}</p>
          </section>
        )}
        {approval.policy_body && (
          <section>
            <h3 className="mb-1 text-sm font-medium">New {approval.policy} policy if you approve</h3>
            <pre className="overflow-x-auto rounded-md border bg-muted/40 p-2 text-xs">{approval.policy_body}</pre>
          </section>
        )}
        <footer className="flex flex-wrap items-center justify-between gap-3 border-t pt-3">
          {approval.status === 'pending' ? <Decide approval={approval} /> : <Outcome approval={approval} />}
          {approval.review_id && (
            <Link to="/reviews/$reviewId" params={{ reviewId: approval.review_id }} className="text-sm underline underline-offset-4">
              The weekly review
            </Link>
          )}
        </footer>
      </article>
    </li>
  )
}

function ApprovalCard({ approval }: { approval: Approval }) {
  const { plan } = approval
  if (!plan) return <ProposalCard approval={approval} />
  const titles = new Map(plan.tasks.map((t) => [t.key, t.title]))
  const headingId = `approval-${approval.id}`
  return (
    <li>
      <article aria-labelledby={headingId} className="space-y-4 rounded-xl border bg-card p-4">
        <header className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            {approval.kind === 'decision' && <Badge className="bg-status-founder/15 text-foreground">CEO and Board disagree</Badge>}
            <Badge className={RISK_TONE[approval.risk]}>{approval.risk} risk</Badge>
            {plan.change === 'major' && <Badge variant="outline">major change</Badge>}
            <time dateTime={approval.created_at} title={exact(approval.created_at)} className="ml-auto text-xs text-muted-foreground">
              {ago(approval.created_at)}
            </time>
          </div>
          <h2 id={headingId} className="text-section break-words">
            {approval.title}
          </h2>
          {plan.risk_reasons.length > 0 && (
            <p className="text-xs break-words text-muted-foreground">Why this risk level: {plan.risk_reasons.join(', ')}</p>
          )}
        </header>

        <div className="grid gap-3 md:grid-cols-2">
          <section className="rounded-lg border p-3">
            <h3 className="mb-1 text-sm font-medium">CEO proposes</h3>
            <p className="text-sm break-words whitespace-pre-line">{approval.summary}</p>
          </section>
          {plan.board_verdict && (
            <section
              className={`rounded-lg border p-3 ${plan.board_verdict === 'strong_disagreement' ? 'border-status-blocked/60' : ''}`}
            >
              <h3 className="mb-1 text-sm font-medium">Board Advisor {VERDICT[plan.board_verdict] ?? plan.board_verdict}</h3>
              <p className="text-sm break-words whitespace-pre-line">
                {plan.board_rationale ?? 'No verdict arrived, so this plan cannot be approved. Reject it and ask the CEO again.'}
              </p>
              {plan.board_alternative && (
                <p className="mt-2 text-sm break-words whitespace-pre-line">
                  <span className="font-medium">Instead: </span>
                  {plan.board_alternative}
                </p>
              )}
            </section>
          )}
        </div>

        <section>
          <h3 className="mb-1 text-sm font-medium">Tasks in this plan</h3>
          <ol className="list-decimal space-y-1 pl-5 text-sm">
            {plan.tasks.map((t) => (
              <li key={t.key} className="break-words">
                {t.title} <span className="text-muted-foreground">({t.assignee})</span>
                {t.depends_on.length > 0 && (
                  <span className="text-muted-foreground">, after {t.depends_on.map((d) => titles.get(d) ?? d).join(', ')}</span>
                )}
                {t.description && <span className="block text-muted-foreground">{t.description}</span>}
              </li>
            ))}
          </ol>
        </section>

        <footer className="flex flex-wrap items-center justify-between gap-3 border-t pt-3">
          {approval.status === 'pending' ? <Decide approval={approval} /> : <Outcome approval={approval} />}
          <div className="flex flex-wrap items-center gap-x-3">
            <CorrectButton kind="decision" targetId={approval.id} subject={`the decision "${approval.title}"`} />
            <CorrectButton kind="classification" targetId={plan.id} subject={`the ${plan.change ?? 'minor'} change / ${approval.risk} risk call on "${approval.title}"`} label="Wrong risk or change call?" />
            <Link to="/tasks/$taskId" params={{ taskId: plan.request_task_id }} className="text-sm underline underline-offset-4">
              Original request
            </Link>
          </div>
        </footer>
      </article>
    </li>
  )
}

const TABS: { state: ApprovalState; label: string; empty: string }[] = [
  { state: 'pending', label: 'Pending', empty: 'Nothing is waiting for your decision.' },
  { state: 'decided', label: 'Decided', empty: 'No decisions yet.' },
]

export function ApprovalsPage() {
  const [state, setState] = useState<ApprovalState>('pending')
  const q = useQuery(approvalsQuery(state))
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-5xl space-y-4 px-4 py-6 md:px-8">
        <PageHeader
          title="Approvals"
          description="Every plan from the CEO waits here after the Board Advisor reviews it. Nothing in it runs until you approve."
          actions={
            <div role="group" aria-label="Show" className="flex gap-1">
              {TABS.map((t) => (
                <Button
                  key={t.state}
                  size="sm"
                  className="max-md:h-10"
                  variant={state === t.state ? 'secondary' : 'ghost'}
                  aria-pressed={state === t.state}
                  onClick={() => setState(t.state)}
                >
                  {t.label}
                </Button>
              ))}
            </div>
          }
        />
        {q.isPending && <Skeleton className="h-40 w-full" aria-label="Loading approvals" />}
        {q.isError && (
          <Alert variant="destructive" role="alert">
            <AlertDescription>
              Could not load approvals: {q.error.message}{' '}
              <Button size="sm" variant="outline" onClick={() => void q.refetch()}>
                Try again
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {q.data?.length === 0 && <p className="text-muted-foreground">{TABS.find((t) => t.state === state)?.empty}</p>}
        {state === 'decided' && (q.data?.length ?? 0) >= DECIDED_LIMIT && (
          <p className="text-sm text-muted-foreground">Showing the latest {DECIDED_LIMIT} decisions. Older ones are not listed here.</p>
        )}
        {q.data && q.data.length > 0 && (
          <ul className="space-y-3">
            {q.data.map((a) => (
              <ApprovalCard key={a.id} approval={a} />
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

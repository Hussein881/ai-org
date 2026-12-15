import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription } from '@/components/ui/alert'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { api, type Correction, type Policy, type PolicyVersion } from '@/lib/api'
import { ago, exact } from '@/lib/time'

const STATUS: Record<string, string> = {
  pending: 'waiting for the Chief of Staff',
  drafting: 'being drafted',
  applied: 'applied',
  proposed: 'waiting for your approval in Approvals',
  no_change: 'no change needed',
  failed: 'could not be applied',
  recorded: 'recorded (before policies existed)',
}

/** A unified diff with added and removed lines marked by colour AND by their +/- sign. */
export function Diff({ text }: { text: string }) {
  if (!text.trim()) return <p className="text-xs text-muted-foreground">No changes.</p>
  return (
    <pre className="overflow-x-auto rounded-md border bg-muted/40 p-2 text-xs leading-relaxed" aria-label="Changes in this version">
      {text.split('\n').map((line, i) => (
        <span
          key={i}
          className={`block ${line.startsWith('+') && !line.startsWith('+++') ? 'bg-status-working/15' : line.startsWith('-') && !line.startsWith('---') ? 'bg-status-blocked/15' : 'text-muted-foreground'}`}
        >
          {line || ' '}
        </span>
      ))}
    </pre>
  )
}

function who(v: PolicyVersion) {
  if (v.reverted_to) return `Reverted to v${v.reverted_to} by ${v.approved_by}`
  if (v.correction_id) return `From your correction, drafted by ${v.author}`
  if (v.proposal_id) return `From a weekly-review proposal, approved by ${v.approved_by}`
  return `Approved by ${v.approved_by}`
}

function Revert({ policy, version }: { policy: Policy; version: PolicyVersion }) {
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const revert = useMutation({
    mutationFn: () => api.revertPolicy(policy.key, version.version),
    onSuccess: () => {
      setOpen(false)
      void qc.invalidateQueries({ queryKey: ['policies'] })
    },
  })
  return (
    <>
      <Button size="sm" variant="outline" className="max-md:h-10" onClick={() => setOpen(true)} aria-label={`Revert ${policy.title} to version ${version.version}`}>
        Revert to this
      </Button>
      <AlertDialog open={open} onOpenChange={(next) => { setOpen(next); if (!next) revert.reset() }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              Revert {policy.title} to v{version.version}?
            </AlertDialogTitle>
            <AlertDialogDescription>
              This writes a new version with the content of v{version.version}. Nothing is deleted, so you can undo it the same way.
            </AlertDialogDescription>
          </AlertDialogHeader>
          {revert.isError && (
            <p role="alert" className="text-sm text-destructive">
              {revert.error.message}
            </p>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel>Go back</AlertDialogCancel>
            <AlertDialogAction
              disabled={revert.isPending}
              onClick={(e) => {
                e.preventDefault() // stay open until the server answers
                revert.mutate()
              }}
            >
              {revert.isPending ? 'Reverting…' : 'Revert'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}

function PolicyCard({ policy, open }: { policy: Policy; open: boolean }) {
  const current = policy.versions[0]
  return (
    <li>
      <details open={open} className="rounded-xl border bg-card p-4">
        <summary className="flex cursor-pointer flex-wrap items-center gap-2 max-md:min-h-10">
          <h2 className="text-section">{policy.title}</h2>
          <Badge variant="outline">{policy.version ? `v${policy.version}` : 'not set'}</Badge>
          {current && (
            <time dateTime={current.created_at} title={exact(current.created_at)} className="ml-auto text-xs text-muted-foreground">
              {ago(current.created_at)}
            </time>
          )}
        </summary>
        <div className="mt-3 space-y-4">
          <section>
            <h3 className="mb-1 text-sm font-medium">In force now</h3>
            <pre className="overflow-x-auto rounded-md border bg-muted/40 p-2 text-xs">{policy.body}</pre>
          </section>
          {policy.versions.length > 0 && (
            <section>
              <h3 className="mb-2 text-sm font-medium">History</h3>
              <ol className="space-y-3">
                {policy.versions.map((v, i) => (
                  <li key={v.id} className="space-y-2 rounded-lg border p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">v{v.version}</span>
                      {i === 0 && <Badge className="bg-status-working/15 text-foreground">current</Badge>}
                      <time dateTime={v.created_at} title={exact(v.created_at)} className="text-xs text-muted-foreground">
                        {ago(v.created_at)}
                      </time>
                      {i > 0 && (
                        <span className="ml-auto">
                          <Revert policy={policy} version={v} />
                        </span>
                      )}
                    </div>
                    <p className="text-sm break-words">{v.reason}</p>
                    <p className="text-xs break-words text-muted-foreground">{who(v)}</p>
                    <Diff text={v.diff} />
                  </li>
                ))}
              </ol>
            </section>
          )}
        </div>
      </details>
    </li>
  )
}

function CorrectionRow({ c }: { c: Correction }) {
  const qc = useQueryClient()
  const retry = useMutation({
    mutationFn: () => api.retryCorrection(c.id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['corrections'] }),
  })
  return (
    <li className="space-y-1 rounded-lg border p-3">
      <p className="text-sm break-words">{c.text}</p>
      <p className="text-xs break-words text-muted-foreground">
        {STATUS[c.status] ?? c.status}
        {c.policy_key ? `, ${c.policy_key} policy` : ''}
        {c.note ? `: ${c.note}` : ''} · <time dateTime={c.created_at} title={exact(c.created_at)}>{ago(c.created_at)}</time>
      </p>
      {c.status === 'failed' && (
        <Button size="sm" variant="outline" className="max-md:h-10" disabled={retry.isPending} onClick={() => retry.mutate()}>
          Try again
        </Button>
      )}
    </li>
  )
}

export function PoliciesPage() {
  const policies = useQuery({ queryKey: ['policies'], queryFn: api.policies })
  const corrections = useQuery({ queryKey: ['corrections'], queryFn: api.corrections, refetchInterval: 10_000 })
  const wanted = new URLSearchParams(window.location.search).get('key')
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-4xl space-y-6 px-4 py-6 md:px-8">
        <PageHeader
          title="Policies"
          description="Your corrections become versions here. Each one shows what changed and can be reverted. Agents can propose, but only you or a correction you made can change a policy."
        />
        {policies.isPending && <Skeleton className="h-40 w-full" aria-label="Loading policies" />}
        {policies.isError && (
          <Alert variant="destructive" role="alert">
            <AlertDescription>
              Could not load policies: {policies.error.message}{' '}
              <Button size="sm" variant="outline" onClick={() => void policies.refetch()}>
                Try again
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {policies.data && (
          <ul className="space-y-3">
            {policies.data.map((p) => (
              <PolicyCard key={p.key} policy={p} open={p.key === wanted} />
            ))}
          </ul>
        )}
        <section aria-labelledby="corrections-h">
          <h2 id="corrections-h" className="text-section mb-2">
            Your corrections
          </h2>
          {corrections.isPending && <Skeleton className="h-16 w-full" aria-label="Loading corrections" />}
          {corrections.isError && <p className="text-sm text-destructive">Could not load corrections: {corrections.error.message}</p>}
          {corrections.data?.length === 0 && (
            <p className="text-sm text-muted-foreground">None yet. Press “Correct this” on a decision, a briefing item or a chat reply.</p>
          )}
          <ul className="space-y-2">{corrections.data?.map((c) => <CorrectionRow key={c.id} c={c} />)}</ul>
        </section>
      </div>
    </div>
  )
}

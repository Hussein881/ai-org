import { Link } from '@tanstack/react-router'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import type { components } from '@/lib/api-types'
import { statusLabel } from './TasksPage'

type Engineering = components['schemas']['EngineeringOut']
type Round = components['schemas']['QaRoundOut']
type Linked = components['schemas']['LinkedTaskOut']
type RepoResult = components['schemas']['RepoResultOut']

const KIND_LABEL: Record<string, string> = {
  engineering: 'Engineering request',
  code: 'Coding task',
  answer: 'Question for the Director',
}

function TaskLink({ t }: { t: Linked }) {
  return (
    <Link
      to="/tasks/$taskId"
      params={{ taskId: t.id }}
      className="text-primary underline-offset-4 hover:underline"
    >
      {KIND_LABEL[t.kind] ?? t.kind}: {t.title}
    </Link>
  )
}

function lineClass(line: string): string {
  if (line.startsWith('+++') || line.startsWith('---')) return 'text-muted-foreground'
  if (line.startsWith('+')) return 'font-medium text-primary'
  if (line.startsWith('-')) return 'text-destructive'
  if (line.startsWith('@@')) return 'text-muted-foreground'
  return ''
}

function Diff({ diff, round }: { diff: string; round: number }) {
  if (!diff.trim()) return <p className="text-sm text-muted-foreground">No changes were committed.</p>
  return (
    <pre
      tabIndex={0}
      aria-label={`Diff for round ${round}`}
      className="max-h-96 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-xs leading-5 focus-visible:outline-2 focus-visible:outline-ring"
    >
      {diff.split('\n').map((line, i) => (
        <span key={i} className={`block whitespace-pre ${lineClass(line)}`}>
          {line || ' '}
        </span>
      ))}
    </pre>
  )
}

function DefectList({ title, items }: { title: string; items: Round['defects'] }) {
  return (
    <div>
      <h4 className="font-medium">{title}</h4>
      <ul className="mt-1 list-disc space-y-1 pl-5">
        {items.map((d, i) => (
          <li key={i}>
            {d.file ? (
              <code className="mr-1 text-xs">
                {String(d.file)}
                {d.line ? `:${String(d.line)}` : ''}
              </code>
            ) : null}
            {String(d.issue ?? '')}
          </li>
        ))}
      </ul>
    </div>
  )
}

function checkLabel(fixed: boolean | null | undefined): string {
  if (fixed === true) return 'fixed'
  if (fixed === false) return 'not fixed'
  return 'not checked'
}

function RoundCard({ r, latest }: { r: Round; latest: boolean }) {
  const pass = r.verdict === 'pass'
  const verify = r.mode === 'verify'
  const failing = r.defects.filter((d) => d.backlog !== true)
  const backlog = r.defects.filter((d) => d.backlog === true)
  const checked = r.checked ?? []
  return (
    <Card size="sm" data-testid={`qa-round-${r.round}`}>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2 text-sm">
          Round {r.round}
          <Badge variant={pass ? 'default' : 'destructive'}>QA {pass ? 'passed' : 'failed'}</Badge>
          <Badge variant="outline">tests {r.tests_passed ? 'passed' : 'failed'}</Badge>
          {r.reviewer !== 'deterministic' && (
            <Badge variant="secondary" data-testid={`qa-mode-${r.round}`}>
              {verify ? 'verify' : 'full review'}
            </Badge>
          )}
        </CardTitle>
        <p className="text-xs text-muted-foreground">
          {r.commit_sha ? `commit ${r.commit_sha.slice(0, 8)}` : 'no commit'} · reviewer {r.reviewer} ·{' '}
          {new Date(r.created_at).toLocaleString()}
        </p>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {verify && checked.length > 0 && (
          <div>
            <h4 className="font-medium">Defects checked</h4>
            <ul className="mt-1 space-y-1">
              {checked.map((c) => (
                <li key={c.id} className="flex flex-wrap items-baseline gap-2">
                  <Badge variant={c.fixed === true ? 'default' : c.fixed === false ? 'destructive' : 'outline'}>
                    {checkLabel(c.fixed)}
                  </Badge>
                  <span>
                    <span className="font-medium">{c.id}</span> {c.issue}
                    {c.note ? <span className="text-muted-foreground"> ({c.note})</span> : null}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {failing.length > 0 && <DefectList title="Defects" items={failing} />}
        {backlog.length > 0 && <DefectList title="Outside this change (filed in the backlog)" items={backlog} />}
        <details open={latest}>
          <summary className="cursor-pointer font-medium">Diff</summary>
          <div className="mt-2">
            <Diff diff={r.diff} round={r.round} />
          </div>
        </details>
        {r.tests_output && (
          <details>
            <summary className="cursor-pointer font-medium">Test output</summary>
            <pre
              tabIndex={0}
              aria-label={`Test output for round ${r.round}`}
              className="mt-2 max-h-64 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-xs whitespace-pre-wrap"
            >
              {r.tests_output}
            </pre>
          </details>
        )}
      </CardContent>
    </Card>
  )
}

/** S21: the result step after QA passed: a PR link, the merged commit, or why it failed. */
export function RepoResultRow({ r }: { r: RepoResult }) {
  const sha = r.commit ? <code className="font-mono text-xs">{r.commit.slice(0, 10)}</code> : null
  return (
    <>
      <dt className="text-muted-foreground">Result</dt>
      <dd className="break-words">
        {r.result === 'pr' &&
          (r.pr_url ? (
            <a href={r.pr_url} target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-2">
              Pull request
            </a>
          ) : (
            'Pull request opened'
          ))}
        {r.result === 'merged' && <>Merged {sha}</>}
        {r.result === 'pending' && <span className="text-muted-foreground">Result step not finished</span>}
        {r.result === 'error' && <span className="text-status-blocked">Result step failed: {r.error ?? 'unknown'}</span>}
      </dd>
    </>
  )
}

export function EngineeringSection({ eng, status }: { eng: Engineering; status: string }) {
  const last = eng.rounds.length - 1
  return (
    <section aria-label="Engineering" className="space-y-3">
      <h2 className="text-sm font-medium">Engineering</h2>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Repository</dt>
        <dd>{eng.repo_name ?? 'Test repository (toy)'}</dd>
        {eng.repo_result && <RepoResultRow r={eng.repo_result} />}
        {eng.branch && (
          <>
            <dt className="text-muted-foreground">Branch</dt>
            <dd>
              <code className="text-xs">{eng.branch}</code>
            </dd>
          </>
        )}
        {eng.parent && (
          <>
            <dt className="text-muted-foreground">From</dt>
            <dd>
              <TaskLink t={eng.parent} />
            </dd>
          </>
        )}
        {eng.children.map((c) => (
          <div key={c.id} className="contents">
            <dt className="text-muted-foreground">
              {c.kind === 'answer' ? 'Asked' : c.kind === 'engineering' ? 'Backlog' : 'Dispatched'}
            </dt>
            <dd>
              <TaskLink t={c} /> <span className="text-muted-foreground">({statusLabel(c.status)})</span>
            </dd>
          </div>
        ))}
      </dl>
      {eng.questions.length > 0 && (
        <div className="space-y-2 text-sm">
          <h3 className="font-medium">Questions to the Director</h3>
          {eng.questions.map((q, i) => (
            <div key={i} className="rounded-md border p-3">
              <p>
                <span className="font-medium">Q:</span> {q.question}
              </p>
              <p className="mt-1 text-muted-foreground">
                <span className="font-medium text-foreground">A:</span> {q.answer ?? 'Waiting for an answer.'}
              </p>
            </div>
          ))}
        </div>
      )}
      {eng.branch && (
        <div className="space-y-3">
          <h3 className="text-sm font-medium">QA rounds</h3>
          {eng.rounds.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {status === 'awaiting_info'
                ? 'Waiting for the Director to answer a question.'
                : 'No QA review yet: the coding worker has not handed in work.'}
            </p>
          ) : (
            eng.rounds.map((r, i) => <RoundCard key={r.round} r={r} latest={i === last} />)
          )}
        </div>
      )}
    </section>
  )
}

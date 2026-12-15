import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { api, type WeeklyReview } from '@/lib/api'
import { ago, exact } from '@/lib/time'

const PROPOSAL: Record<string, string> = { pending: 'waiting for you', approved: 'approved', rejected: 'rejected' }

/** The review page is Markdown written by the backend: a title, a paragraph, bullets, a list. */
function Page({ text }: { text: string }) {
  const clean = (s: string) => s.replace(/\*\*/g, '')
  return (
    <div className="space-y-2 text-sm">
      {text.split('\n').map((line, i) => {
        if (!line.trim()) return null
        if (line.startsWith('## ')) return <h3 key={i} className="pt-2 text-sm font-semibold tracking-wide text-muted-foreground uppercase">{line.slice(3)}</h3>
        if (line.startsWith('# ')) return null // the card already carries the title
        if (line.startsWith('- ')) return <p key={i} className="break-words before:mr-2 before:content-['•']">{clean(line.slice(2))}</p>
        return <p key={i} className="break-words">{clean(line)}</p>
      })}
    </div>
  )
}

function ReviewCard({ r }: { r: WeeklyReview }) {
  const title = r.summary.split('\n')[0]?.replace(/^# /, '') || `Weekly review ${r.week_start}`
  return (
    <li>
      <article aria-labelledby={`review-${r.id}`} className="space-y-3 rounded-xl border bg-card p-4">
        <header className="flex flex-wrap items-center gap-2">
          <h2 id={`review-${r.id}`} className="text-section">
            {title}
          </h2>
          {r.trigger === 'manual' && <Badge variant="outline">run by hand</Badge>}
          <time dateTime={r.created_at} title={exact(r.created_at)} className="ml-auto text-xs text-muted-foreground">
            {ago(r.created_at)}
          </time>
        </header>
        <Page text={r.summary} />
        {r.note && <p className="text-xs text-muted-foreground">No model proposals this time ({r.note}).</p>}
        {r.proposals.length > 0 && (
          <section aria-label="Proposals" className="space-y-2 border-t pt-3">
            {r.proposals.map((p) => (
              <div key={p.approval_id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="font-medium break-words">{p.title}</span>
                <Badge variant="outline">{PROPOSAL[p.status] ?? p.status}</Badge>
                {p.policy && <span className="text-xs text-muted-foreground">changes the {p.policy} policy</span>}
                {p.status === 'pending' && (
                  <Link to="/approvals" className="text-sm underline underline-offset-4">
                    Decide in Approvals
                  </Link>
                )}
              </div>
            ))}
          </section>
        )}
      </article>
    </li>
  )
}

export function ReviewsPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['reviews'], queryFn: api.reviews })
  const run = useMutation({
    mutationFn: api.runReview,
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['reviews'] }),
  })
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-3xl space-y-4 px-4 py-6 md:px-8">
        <PageHeader
          title="Weekly review"
          description="Every Sunday evening the Chief of Staff writes one page from the numbers and proposes up to three improvements. Each proposal waits in Approvals."
          actions={
            <Button size="sm" variant="outline" className="max-md:h-10" disabled={run.isPending} onClick={() => run.mutate()}>
              {run.isPending ? 'Writing…' : 'Write one now'}
            </Button>
          }
        />
        {run.isError && (
          <Alert variant="destructive" role="alert">
            <AlertDescription>Could not write the review: {run.error.message}</AlertDescription>
          </Alert>
        )}
        {q.isPending && <Skeleton className="h-40 w-full" aria-label="Loading reviews" />}
        {q.isError && (
          <Alert variant="destructive" role="alert">
            <AlertDescription>
              Could not load reviews: {q.error.message}{' '}
              <Button size="sm" variant="outline" onClick={() => void q.refetch()}>
                Try again
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {q.data?.length === 0 && <p className="text-muted-foreground">No review yet. The first one is written on Sunday at 18:00.</p>}
        {q.data && q.data.length > 0 && (
          <ul className="space-y-3">
            {q.data.map((r) => (
              <ReviewCard key={r.id} r={r} />
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

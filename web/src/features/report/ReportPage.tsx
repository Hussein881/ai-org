import { useQuery } from '@tanstack/react-query'
import Markdown from 'react-markdown'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api'
import { ago, exact } from '@/lib/time'

export function ReportPage() {
  const q = useQuery({ queryKey: ['final-report'], queryFn: api.finalReport })
  const d = q.data
  return (
    <div tabIndex={0} role="region" aria-label="Final report" className="h-full overflow-y-auto outline-none focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:ring-inset">
      <div className="mx-auto max-w-4xl space-y-4 px-4 py-6 md:px-8">
        <PageHeader
          title="Final report"
          description="What was built, what was tested and what is still open, generated from the slice records, test logs and the usage ledger."
        />
        {q.isPending && <Skeleton className="h-60 w-full" aria-label="Loading the final report" />}
        {q.isError && (
          <Alert variant="destructive" role="alert">
            <AlertDescription>
              Could not load the final report: {q.error.message}{' '}
              <Button size="sm" variant="outline" onClick={() => void q.refetch()}>
                Try again
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {d && !d.available && (
          <p className="text-muted-foreground">
            The report is not part of this build yet. It ships with the dashboard image: rebuild it after the report is written.
          </p>
        )}
        {d?.available && (
          <>
            {d.updated_at && (
              <p className="text-sm text-muted-foreground">
                Written <time dateTime={d.updated_at} title={exact(d.updated_at)}>{ago(d.updated_at)}</time>
              </p>
            )}
            <article aria-label="Report text" className="md-preview break-words">
              <Markdown skipHtml>{d.text}</Markdown>
            </article>
          </>
        )}
      </div>
    </div>
  )
}

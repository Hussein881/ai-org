import { useQuery } from '@tanstack/react-query'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { api, type SkillEntry } from '@/lib/api'

const REVIEW_TONE: Record<string, string> = {
  approved: 'bg-status-working/15 text-foreground',
  rejected: 'bg-status-blocked/15 text-foreground',
  unreviewed: 'bg-status-waiting/20 text-foreground',
}

function Row({ s }: { s: SkillEntry }) {
  return (
    <li className="space-y-1 rounded-xl border bg-card p-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-medium break-all">{s.name}</h2>
        <Badge variant="outline">{s.kind}</Badge>
        <Badge className={REVIEW_TONE[s.review] ?? REVIEW_TONE.unreviewed}>{s.review}</Badge>
        {!s.loadable && <Badge className="bg-status-blocked/15 text-foreground">cannot be loaded</Badge>}
        <span className="ml-auto text-xs text-muted-foreground">{s.id}</span>
      </div>
      <p className="text-xs break-all text-muted-foreground">
        {s.repo}
        {s.commit && (
          <>
            {' '}
            at <code title={s.commit}>{s.commit.slice(0, 12)}</code>
          </>
        )}
        {s.installed && <> · installed {s.installed}</>}
      </p>
      {s.note && <p className="text-xs break-words text-muted-foreground">{s.note}</p>}
    </li>
  )
}

export function SkillsPage() {
  const q = useQuery({ queryKey: ['skills'], queryFn: api.skills })
  return (
    // nothing inside is interactive, so the scrolling page itself takes focus (keyboard scrolling)
    <div tabIndex={0} role="region" aria-label="Skills registry" className="h-full overflow-y-auto outline-none focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:ring-inset">
      <div className="mx-auto max-w-5xl space-y-4 px-4 py-6 md:px-8">
        <PageHeader
          title="Skills"
          description="Every skill is pinned to a commit and reviewed. A skill that is not marked approved is refused when something tries to load it. This page only shows skills/registry.yaml; you change it in the build repo."
        />
        {q.isPending && <Skeleton className="h-40 w-full" aria-label="Loading skills" />}
        {q.isError && (
          <Alert variant="destructive" role="alert">
            <AlertDescription>
              Could not load the skills registry: {q.error.message}{' '}
              <Button size="sm" variant="outline" onClick={() => void q.refetch()}>
                Try again
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {q.data?.length === 0 && <p className="text-muted-foreground">No skills are registered.</p>}
        {q.data && q.data.length > 0 && (
          <ul className="space-y-2" aria-label="Skills">
            {q.data.map((s) => (
              <Row key={`${s.kind}-${s.name}`} s={s} />
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

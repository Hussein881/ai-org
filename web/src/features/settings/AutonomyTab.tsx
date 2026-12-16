import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { api, type AutonomyLevel, type AutonomyOut } from '@/lib/api'

const LEVELS: { value: AutonomyLevel; title: string; body: string }[] = [
  {
    value: 'headless',
    title: 'Headless',
    body: 'Plans are approved automatically, with no Board review and no approval for you. Hard-floor items still wait for you.',
  },
  {
    value: 'risk_gated',
    title: 'Risk gated',
    body: 'Only high-risk plans go to the Board and then to you. Low and medium plans are approved automatically.',
  },
  {
    value: 'approve_all',
    title: 'Approve all',
    body: 'Every plan goes to the Board and then to you (the original behaviour).',
  },
]

const FLOOR: Record<string, string> = {
  spend: 'Spending past a hard cap',
  secrets: 'Reading secrets',
  root: 'Root (sudo) steps',
  delete_production_data: 'Deleting production data',
  send_as_founder: 'Sending anything outside under your name',
}

function AutonomyForm({ current }: { current: AutonomyOut }) {
  const qc = useQueryClient()
  const [level, setLevel] = useState<AutonomyLevel>(current.level)
  const [autoDeploy, setAutoDeploy] = useState(current.auto_deploy)
  // after a failed or rolled-back deploy, new deploys wait until this page is saved (D-055)
  const health = useQuery({ queryKey: ['system-health'], queryFn: api.systemHealth })
  const held = health.data?.deploy?.held ?? false
  const save = useMutation({
    mutationFn: () => api.saveAutonomy(level, autoDeploy),
    onSuccess: (v) => {
      qc.setQueryData(['settings', 'autonomy'], v)
      void qc.invalidateQueries({ queryKey: ['system-health'] })
    },
  })
  const dirty = level !== current.level || autoDeploy !== current.auto_deploy
  return (
    <section aria-labelledby="autonomy-h" className="rounded-xl border bg-card p-4">
      <h2 id="autonomy-h" className="font-semibold">Autonomy</h2>
      <p className="mb-3 text-sm text-muted-foreground">
        Who approves a plan before its steps start. Read at the moment each plan is decided; every change is audited.
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate()
        }}
      >
        <fieldset className="grid gap-2">
          <legend className="sr-only">Autonomy level</legend>
          {LEVELS.map((l) => (
            <label
              key={l.value}
              className="flex cursor-pointer items-start gap-3 rounded-lg border p-3 has-[:checked]:border-primary has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring/50"
            >
              <input
                type="radio"
                name="autonomy"
                value={l.value}
                checked={level === l.value}
                onChange={() => setLevel(l.value)}
                className="mt-1 accent-primary"
              />
              <span>
                <span className="block font-medium">{l.title}</span>
                <span className="block text-sm text-muted-foreground">{l.body}</span>
              </span>
            </label>
          ))}
        </fieldset>
        <div className="mt-4 flex items-start gap-3 rounded-lg border p-3">
          <Checkbox
            id="auto_deploy"
            checked={autoDeploy}
            onCheckedChange={(v) => setAutoDeploy(v === true)}
            className="mt-0.5"
          />
          <Label htmlFor="auto_deploy" className="block font-normal">
            <span className="block font-medium">Deploy ai-org by itself after a merge</span>
            <span className="block text-sm text-muted-foreground">
              Only when no task is running: backup, rehearsal, deploy, health check, and an automatic rollback if the
              check fails. The result shows on System health.
            </span>
          </Label>
        </div>
        {held && (
          <Alert className="mt-3">
            <AlertDescription>
              The last deploy failed or was rolled back, so new deploys wait. Check System health, then save this page to
              let them run again.
            </AlertDescription>
          </Alert>
        )}
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={(!dirty && !held) || save.isPending}>
            {save.isPending ? 'Saving…' : 'Save'}
          </Button>
          <span role="status" className="text-sm text-muted-foreground">
            {save.isSuccess && !dirty ? 'Saved.' : ''}
          </span>
        </div>
        {save.isError && (
          <Alert variant="destructive" className="mt-2">
            <AlertDescription>Not saved: {save.error.message}</AlertDescription>
          </Alert>
        )}
      </form>
      <h3 className="mt-5 mb-1 text-sm font-semibold">Hard floor: always waits for you, at every level</h3>
      <ul className="list-disc pl-5 text-sm text-muted-foreground">
        {current.hard_floor.map((k) => (
          <li key={k}>{FLOOR[k] ?? k}</li>
        ))}
      </ul>
    </section>
  )
}

export function AutonomyTab() {
  const q = useQuery({ queryKey: ['settings', 'autonomy'], queryFn: api.autonomy })
  if (q.isPending) return <Skeleton className="h-64 w-full" />
  if (q.isError)
    return (
      <Alert variant="destructive">
        <AlertDescription>Couldn't load the autonomy setting: {q.error.message}</AlertDescription>
      </Alert>
    )
  return <AutonomyForm current={q.data} />
}

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { api, type Repo, type RepoIn } from '@/lib/api'

const EMPTY: RepoIn = {
  name: '',
  remote_url: '',
  deploy_key_path: null,
  default_branch: 'main',
  install_cmd: '',
  lint_cmd: '',
  test_cmd: '',
  merge_mode: 'pr',
  deploy_hook: false,
  enabled: true,
}

function toIn(r: Repo): RepoIn {
  return {
    name: r.name,
    remote_url: r.remote_url,
    deploy_key_path: r.deploy_key_path,
    default_branch: r.default_branch,
    install_cmd: r.install_cmd,
    lint_cmd: r.lint_cmd,
    test_cmd: r.test_cmd,
    merge_mode: r.merge_mode,
    deploy_hook: r.deploy_hook,
    enabled: r.enabled,
  }
}

type TextKey = 'name' | 'remote_url' | 'deploy_key_path' | 'default_branch' | 'install_cmd' | 'lint_cmd' | 'test_cmd'

function RepoForm({ repo, onDone }: { repo: Repo | null; onDone: () => void }) {
  const qc = useQueryClient()
  const [v, setV] = useState<RepoIn>(repo ? toIn(repo) : EMPTY)
  const aiOrg = repo?.is_ai_org ?? false
  const id = repo?.id ?? 'new'
  const save = useMutation({
    mutationFn: () => {
      const body = { ...v, deploy_key_path: v.deploy_key_path?.trim() ? v.deploy_key_path.trim() : null }
      return repo ? api.updateRepo(repo.id, body) : api.createRepo(body)
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['repos'] })
      onDone()
    },
  })
  const field = (key: TextKey, label: string, hint?: string, required = false) => (
    <div className="grid gap-1.5">
      <Label htmlFor={`${id}-${key}`}>
        {label}
        {required && <span aria-hidden="true"> *</span>}
      </Label>
      <Input
        id={`${id}-${key}`}
        value={v[key] ?? ''}
        required={required}
        aria-describedby={hint ? `${id}-${key}-hint` : undefined}
        onChange={(e) => setV({ ...v, [key]: e.target.value })}
        className="font-mono text-sm"
      />
      {hint && (
        <p id={`${id}-${key}-hint`} className="text-xs text-muted-foreground">
          {hint}
        </p>
      )}
    </div>
  )
  return (
    <form
      aria-label={repo ? `Edit ${repo.name}` : 'Add a repository'}
      className="grid gap-3 rounded-lg border bg-background p-3 sm:grid-cols-2"
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate()
      }}
    >
      {field('name', 'Name', 'Lower-case letters, digits, dot, dash or underscore.', true)}
      {field('remote_url', 'Remote URL', 'SSH (git@host:owner/repo.git) or https://.', true)}
      {field('deploy_key_path', 'Deploy key path', 'A path on the server to a 600 key file, never the key itself. SSH remotes only.')}
      {field('default_branch', 'Default branch', undefined, true)}
      {field('install_cmd', 'Install command', 'Runs with access to package indexes only (PyPI, npm).')}
      {field('lint_cmd', 'Lint command')}
      {field('test_cmd', 'Test command', 'Runs offline in the sandbox; QA needs it green.', true)}
      <div className="grid gap-1.5">
        <Label htmlFor={`${id}-merge_mode`}>Result</Label>
        <select
          id={`${id}-merge_mode`}
          className="h-9 rounded-md border border-input bg-transparent px-3 text-sm max-md:h-10"
          value={v.merge_mode}
          disabled={aiOrg}
          onChange={(e) => setV({ ...v, merge_mode: e.target.value as RepoIn['merge_mode'] })}
        >
          <option value="pr">Open a pull request (never merged by the org)</option>
          <option value="local-merge">Merge to the default branch after QA</option>
        </select>
      </div>
      <div className="flex items-center gap-2 sm:col-span-2">
        <Checkbox id={`${id}-enabled`} checked={v.enabled ?? true} onCheckedChange={(c) => setV({ ...v, enabled: c === true })} />
        <Label htmlFor={`${id}-enabled`} className="font-normal">
          Enabled (new tasks can pick it)
        </Label>
      </div>
      {aiOrg && (
        <div className="flex items-center gap-2 sm:col-span-2">
          <Checkbox
            id={`${id}-deploy_hook`}
            checked={v.deploy_hook ?? false}
            onCheckedChange={(c) => setV({ ...v, deploy_hook: c === true })}
          />
          <Label htmlFor={`${id}-deploy_hook`} className="font-normal">
            Deploy after a merge (Settings &gt; Autonomy can also turn auto-deploy off)
          </Label>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2 sm:col-span-2">
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? 'Saving…' : repo ? 'Save repository' : 'Add repository'}
        </Button>
        <Button type="button" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </div>
      {save.isError && (
        <Alert variant="destructive" className="sm:col-span-2">
          <AlertDescription>Not saved: {save.error.message}</AlertDescription>
        </Alert>
      )}
    </form>
  )
}

function RepoRow({ repo }: { repo: Repo }) {
  const [editing, setEditing] = useState(false)
  return (
    <li className="grid gap-2 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{repo.name}</span>
        <Badge className="bg-muted text-muted-foreground">{repo.merge_mode === 'pr' ? 'pull request' : 'local merge'}</Badge>
        {repo.deploy_hook && <Badge className="bg-muted text-muted-foreground">deploys itself</Badge>}
        {!repo.enabled && <Badge className="bg-status-waiting/20 text-foreground">disabled</Badge>}
        <Button
          variant="ghost"
          size="sm"
          className="ml-auto"
          aria-expanded={editing}
          aria-label={editing ? `Close ${repo.name}` : `Edit ${repo.name}`}
          onClick={() => setEditing(!editing)}
        >
          {editing ? 'Close' : 'Edit'}
        </Button>
      </div>
      <p className="font-mono text-xs break-all text-muted-foreground">
        {repo.remote_url} · {repo.default_branch}
        {repo.deploy_key_path ? ' · deploy key set' : ''}
      </p>
      {editing && <RepoForm repo={repo} onDone={() => setEditing(false)} />}
    </li>
  )
}

export function ReposTab() {
  const q = useQuery({ queryKey: ['repos'], queryFn: api.repos })
  const [adding, setAdding] = useState(false)
  return (
    <section aria-labelledby="repos-h" className="rounded-xl border bg-card p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="repos-h" className="font-semibold">Repositories</h2>
        {!adding && (
          <Button size="sm" variant="outline" className="ml-auto" onClick={() => setAdding(true)}>
            Add repository
          </Button>
        )}
      </div>
      <p className="mb-2 text-sm text-muted-foreground">
        Where engineering tasks write code. Outside repositories get a pull request and are never merged by the org; ai-org
        is merged locally and can deploy itself. Every save is audited.
      </p>
      {adding && <RepoForm repo={null} onDone={() => setAdding(false)} />}
      {q.isPending && <Skeleton className="h-24 w-full" />}
      {q.isError && (
        <Alert variant="destructive">
          <AlertDescription>Couldn't load repositories: {q.error.message}</AlertDescription>
        </Alert>
      )}
      {q.data && q.data.length === 0 && <p className="text-sm text-muted-foreground">No repositories yet.</p>}
      {q.data && q.data.length > 0 && (
        <ul aria-label="Repositories" className="divide-y">
          {q.data.map((r) => (
            <RepoRow key={r.id} repo={r} />
          ))}
        </ul>
      )}
    </section>
  )
}

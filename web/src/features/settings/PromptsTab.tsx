import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { api, type PromptDetail } from '@/lib/api'

const MAX_CHARS = 8000

function sourceText(source: string, actor: string): string {
  if (source === 'default') return 'built-in default'
  if (source === 'reset') return `reset to default by ${actor}`
  return `edited by ${actor}`
}

/** A unified diff, one line per row: + lines tinted green, - lines tinted red (text stays at full
 *  contrast; the +/- prefix carries the meaning). */
function Diff({ text }: { text: string }) {
  if (!text) return <p className="text-xs text-muted-foreground">Same text as the current version.</p>
  return (
    <pre className="overflow-x-auto rounded-md bg-muted p-3 text-xs whitespace-pre-wrap" aria-label="Diff against the current version">
      {text.split('\n').map((line, i) => (
        <span
          key={i}
          className={
            line.startsWith('+') && !line.startsWith('+++')
              ? 'block bg-status-ok/15'
              : line.startsWith('-') && !line.startsWith('---')
                ? 'block bg-status-blocked/15'
                : 'block'
          }
        >
          {line || ' '}
        </span>
      ))}
    </pre>
  )
}

function VersionView({ promptKey, version }: { promptKey: string; version: number }) {
  const q = useQuery({
    queryKey: ['prompts', promptKey, 'version', version],
    queryFn: () => api.promptVersion(promptKey, version),
  })
  if (q.isPending) return <Skeleton className="h-24 w-full" />
  if (q.isError) return <p className="text-sm text-status-blocked">Couldn't load this version.</p>
  return (
    <div className="grid w-full gap-2">
      <pre className="overflow-x-auto rounded-md border bg-background p-3 text-xs whitespace-pre-wrap">{q.data.text}</pre>
      <Diff text={q.data.diff_vs_current} />
    </div>
  )
}

function PromptEditor({ detail }: { detail: PromptDetail }) {
  const qc = useQueryClient()
  const [text, setText] = useState(detail.text)
  const [viewing, setViewing] = useState<number | null>(null)
  const done = () => void qc.invalidateQueries({ queryKey: ['prompts'] })
  const save = useMutation({ mutationFn: () => api.savePrompt(detail.key, text), onSuccess: done })
  const reset = useMutation({
    mutationFn: () => api.resetPrompt(detail.key),
    onSuccess: (v) => {
      setText(v.text)
      done()
    },
  })
  const dirty = text.trim() !== detail.text.trim()
  const tooLong = text.length > MAX_CHARS
  const error = save.error ?? reset.error
  return (
    <section aria-labelledby="prompt-h" className="rounded-xl border bg-card p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="prompt-h" className="font-semibold">{detail.label}</h2>
        <Badge className="bg-muted text-muted-foreground">v{detail.current.version}</Badge>
        {detail.current.is_default && <Badge className="bg-muted text-muted-foreground">default</Badge>}
      </div>
      <p className="mb-3 text-sm text-muted-foreground">
        Saving creates a new version. Tasks already running keep the version they started with; new work uses the new
        one. Parts built from data (the request, allowed assignees, current policies) are still added after this text.
        It is sent to every model on the route, so keep private details out.
      </p>
      <Label htmlFor="prompt-text" className="mb-1.5 text-xs text-muted-foreground">Prompt text</Label>
      <Textarea
        id="prompt-text"
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={12}
        className="font-mono text-sm"
        aria-invalid={tooLong || undefined}
      />
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <Button disabled={!dirty || tooLong || !text.trim() || save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? 'Saving…' : 'Save new version'}
        </Button>
        {dirty && (
          <Button variant="ghost" onClick={() => setText(detail.text)}>
            Discard changes
          </Button>
        )}
        <Button
          variant="outline"
          disabled={detail.current.is_default || reset.isPending}
          onClick={() => reset.mutate()}
        >
          {reset.isPending ? 'Resetting…' : 'Reset to default'}
        </Button>
        <span className={`text-sm ${tooLong ? 'text-status-blocked' : 'text-muted-foreground'}`}>
          {text.length.toLocaleString()} / {MAX_CHARS.toLocaleString()} characters
        </span>
        <span role="status" className="text-sm text-muted-foreground">
          {save.isSuccess && !dirty ? 'Saved.' : reset.isSuccess && !dirty ? 'Reset to default.' : ''}
        </span>
      </div>
      {error && (
        <Alert variant="destructive" className="mt-2">
          <AlertDescription>Not saved: {error.message}</AlertDescription>
        </Alert>
      )}
      <h3 className="mt-5 mb-2 text-sm font-semibold">Version history</h3>
      <ul className="divide-y text-sm">
        {detail.versions.map((v) => (
          <li key={v.version} className="flex flex-wrap items-center gap-2 py-1.5">
            <span className="font-medium">v{v.version}</span>
            <span className="text-muted-foreground">
              {sourceText(v.source, v.actor)} · {new Date(v.created_at).toLocaleString()}
            </span>
            <Button
              variant="ghost"
              size="sm"
              className="ml-auto"
              aria-expanded={viewing === v.version}
              onClick={() => setViewing(viewing === v.version ? null : v.version)}
            >
              {viewing === v.version ? 'Hide' : 'View and diff'}
            </Button>
            {viewing === v.version && <VersionView promptKey={detail.key} version={v.version} />}
          </li>
        ))}
        {detail.versions.length === 0 && (
          <li className="py-1.5 text-muted-foreground">Only the built-in default so far (not yet stored).</li>
        )}
      </ul>
    </section>
  )
}

export function PromptsTab() {
  const list = useQuery({ queryKey: ['prompts', 'list'], queryFn: api.prompts })
  const [key, setKey] = useState<string | null>(null)
  const selected = key ?? list.data?.[0]?.key ?? null
  const detail = useQuery({
    queryKey: ['prompts', selected, 'detail'],
    queryFn: () => api.prompt(selected!),
    enabled: selected !== null,
  })
  if (list.isPending) return <Skeleton className="h-80 w-full" />
  if (list.isError)
    return (
      <Alert variant="destructive">
        <AlertDescription>Couldn't load the prompts: {list.error.message}</AlertDescription>
      </Alert>
    )
  return (
    <div className="grid gap-4">
      <div className="grid max-w-sm gap-1.5">
        <Label htmlFor="prompt-key">Prompt</Label>
        <select
          id="prompt-key"
          className="h-9 rounded-md border border-input bg-transparent px-3 text-sm max-md:h-10"
          value={selected ?? ''}
          onChange={(e) => setKey(e.target.value)}
        >
          {list.data.map((p) => (
            <option key={p.key} value={p.key}>
              {p.label} (v{p.version}
              {p.is_default ? ', default' : ''})
            </option>
          ))}
        </select>
      </div>
      {detail.isPending && <Skeleton className="h-64 w-full" />}
      {detail.isError && (
        <Alert variant="destructive">
          <AlertDescription>Couldn't load this prompt: {detail.error.message}</AlertDescription>
        </Alert>
      )}
      {detail.data && <PromptEditor key={`${detail.data.key}:${detail.data.current.version}`} detail={detail.data} />}
    </div>
  )
}

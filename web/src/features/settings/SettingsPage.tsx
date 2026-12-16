import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import Markdown from 'react-markdown'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { PageHeader } from '@/components/PageHeader'
import { api, type Constitution, type NotifySettings } from '@/lib/api'
import { AutonomyTab } from './AutonomyTab'
import { BudgetsTab } from './BudgetsTab'
import { PromptsTab } from './PromptsTab'
import { ReposTab } from './ReposTab'

const MAX_TOKENS = 4000

/** Markdown preview. skipHtml drops raw HTML entirely; react-markdown also strips unsafe URLs. */
export function MarkdownPreview({ text }: { text: string }) {
  if (!text.trim()) return <p className="text-muted-foreground">Nothing to preview yet.</p>
  return <Markdown skipHtml>{text}</Markdown>
}
const estimate = (t: string) => Math.floor(t.length / 3) + 1 // same conservative estimate as the server

function ConstitutionEditor({ current }: { current: Constitution }) {
  const qc = useQueryClient()
  const [text, setText] = useState(current.text)
  const [viewing, setViewing] = useState<number | null>(null)
  const versions = useQuery({ queryKey: ['constitution', 'versions'], queryFn: api.constitutionVersions })
  const old = useQuery({
    queryKey: ['constitution', 'version', viewing],
    queryFn: () => api.constitutionVersion(viewing!),
    enabled: viewing !== null,
  })
  const save = useMutation({
    mutationFn: () => api.saveConstitution(text),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['constitution'] }),
  })
  const tokens = estimate(text)
  const dirty = text.trim() !== current.text.trim()
  return (
    <section aria-labelledby="const-h" className="rounded-xl border bg-card p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="const-h" className="font-semibold">Constitution</h2>
        <Badge className="bg-muted text-muted-foreground">v{current.version}</Badge>
      </div>
      <p className="mb-3 text-sm text-muted-foreground">
        Every agent reads this first, on every call. Saving creates a new version; old ones stay below.
      </p>
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="min-w-0">
          <Label htmlFor="constitution" className="mb-1.5 text-xs text-muted-foreground">Constitution text</Label>
          <Textarea
            id="constitution"
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={22}
            className="h-[32rem] font-mono text-sm lg:h-[36rem]"
          />
        </div>
        <div className="min-w-0">
          <h3 id="const-preview-h" className="mb-1.5 text-xs font-medium text-muted-foreground">Preview</h3>
          <div
            role="region"
            aria-labelledby="const-preview-h"
            tabIndex={0}
            className="md-preview h-[32rem] overflow-y-auto rounded-lg border bg-background p-4 focus-visible:outline-2 focus-visible:outline-ring lg:h-[36rem]"
          >
            <MarkdownPreview text={text} />
          </div>
        </div>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <Button disabled={!dirty || tokens > MAX_TOKENS || save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? 'Saving…' : 'Save new version'}
        </Button>
        {dirty && <Button variant="ghost" onClick={() => setText(current.text)}>Discard changes</Button>}
        <span className={`text-sm ${tokens > MAX_TOKENS ? 'text-status-blocked' : 'text-muted-foreground'}`}>
          about {tokens.toLocaleString()} / {MAX_TOKENS.toLocaleString()} tokens
        </span>
      </div>
      {save.isError && (
        <Alert variant="destructive" className="mt-2">
          <AlertDescription>Not saved: {save.error.message}</AlertDescription>
        </Alert>
      )}
      <h3 className="mt-5 mb-2 text-sm font-semibold">Version history</h3>
      {versions.isPending && <Skeleton className="h-16 w-full" />}
      {versions.isError && <p className="text-sm text-status-blocked">Couldn't load versions.</p>}
      <ul className="divide-y text-sm">
        {versions.data?.map((v) => (
          <li key={v.version} className="flex flex-wrap items-center gap-2 py-1.5">
            <span className="font-medium">v{v.version}</span>
            <span className="text-muted-foreground">
              {v.source === 'file' ? 'from constitution/founder.md' : `edited by ${v.actor}`} ·{' '}
              {new Date(v.created_at).toLocaleString()}
            </span>
            <Button
              variant="ghost"
              size="sm"
              className="ml-auto"
              aria-expanded={viewing === v.version}
              onClick={() => setViewing(viewing === v.version ? null : v.version)}
            >
              {viewing === v.version ? 'Hide' : 'View'}
            </Button>
            {viewing === v.version && (
              <pre className="w-full overflow-x-auto rounded-md bg-muted p-3 text-xs whitespace-pre-wrap">
                {old.isPending ? 'Loading…' : old.isError ? "Couldn't load this version." : old.data?.text}
              </pre>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

function DeliveryForm({ initial }: { initial: NotifySettings }) {
  const qc = useQueryClient()
  const [s, setS] = useState<NotifySettings>(initial)
  const save = useMutation({
    mutationFn: () => api.saveNotifySettings(s),
    onMutate: () => test.reset(),
    onSuccess: (v) => qc.setQueryData(['notify-settings'], v),
  })
  const test = useMutation({
    mutationFn: api.testAlert,
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['alerts'] }),
  })
  const field = (key: 'briefing_time' | 'quiet_start' | 'quiet_end' | 'weekly_review_time', label: string) => (
    <div className="grid gap-1.5">
      <Label htmlFor={key}>{label}</Label>
      <Input id={key} type="time" value={s[key] ?? ''} onChange={(e) => setS({ ...s, [key]: e.target.value })} />
    </div>
  )
  return (
    <section aria-labelledby="deliv-h" className="rounded-xl border bg-card p-4">
      <h2 id="deliv-h" className="font-semibold">Briefing and alerts</h2>
      <p className="mb-3 text-sm text-muted-foreground">
        Outside quiet hours, items go to your Notion AI Org Inbox right away. Critical alerts ignore quiet hours.
      </p>
      <form
        className="grid gap-3 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate()
        }}
      >
        {field('briefing_time', 'Morning briefing at')}
        <div className="grid gap-1.5">
          <Label htmlFor="timezone">Time zone</Label>
          <Input id="timezone" value={s.timezone ?? ''} onChange={(e) => setS({ ...s, timezone: e.target.value })} placeholder="Europe/Berlin" />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="weekly_review_day">Weekly review on</Label>
          <select
            id="weekly_review_day"
            className="h-9 rounded-md border border-input bg-transparent px-3 text-sm max-md:h-10"
            value={s.weekly_review_day ?? 6}
            onChange={(e) => setS({ ...s, weekly_review_day: Number(e.target.value) })}
          >
            {['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'].map((d, i) => (
              <option key={d} value={i}>
                {d}
              </option>
            ))}
          </select>
        </div>
        {field('weekly_review_time', 'Weekly review at')}
        {field('quiet_start', 'Quiet hours from')}
        {field('quiet_end', 'Quiet hours until')}
        <div className="flex items-center gap-2 sm:col-span-2">
          <Checkbox
            id="quiet_enabled"
            checked={s.quiet_enabled ?? true}
            onCheckedChange={(v) => setS({ ...s, quiet_enabled: v })}
          />
          <Label htmlFor="quiet_enabled" className="font-normal">Hold non-critical items during quiet hours</Label>
        </div>
        <div className="flex items-center gap-2 sm:col-span-2">
          <Checkbox
            id="ntfy_action_items"
            checked={s.ntfy_action_items ?? false}
            onCheckedChange={(v) => setS({ ...s, ntfy_action_items: v })}
          />
          <Label htmlFor="ntfy_action_items" className="font-normal">
            Also push items that need action to ntfy (if Notion mentions don't reach your phone)
          </Label>
        </div>
        <div className="flex flex-wrap items-center gap-2 sm:col-span-2">
          <Button type="submit" disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Save'}</Button>
          <Button type="button" variant="outline" disabled={test.isPending} onClick={() => test.mutate()}>
            Send a test alert
          </Button>
          {/* One live region that is always mounted, so screen readers announce changes. */}
          <span role="status" className="text-sm text-muted-foreground">
            {test.isSuccess
              ? `Queued. It should reach Notion within a minute${s.quiet_enabled ? ' (unless it is quiet hours)' : ''}.`
              : save.isSuccess
                ? 'Saved.'
                : ''}
          </span>
        </div>
        {(save.isError || test.isError) && (
          <Alert variant="destructive" className="sm:col-span-2">
            <AlertDescription>{(save.error ?? test.error)?.message}</AlertDescription>
          </Alert>
        )}
      </form>
    </section>
  )
}

function GeneralTab() {
  const constitution = useQuery({ queryKey: ['constitution', 'current'], queryFn: api.constitution })
  const settings = useQuery({ queryKey: ['notify-settings'], queryFn: api.notifySettings })
  return (
    <div className="grid gap-5">
      {settings.isPending && <Skeleton className="h-40 w-full" />}
      {settings.isError && (
        <Alert variant="destructive">
          <AlertDescription>Couldn't load delivery settings: {settings.error.message}</AlertDescription>
        </Alert>
      )}
      {settings.data && <DeliveryForm initial={settings.data} />}
      {constitution.isPending && <Skeleton className="h-80 w-full" />}
      {constitution.isError && (
        <Alert variant="destructive">
          <AlertDescription>Couldn't load the constitution: {constitution.error.message}</AlertDescription>
        </Alert>
      )}
      {constitution.data && <ConstitutionEditor key={constitution.data.version} current={constitution.data} />}
    </div>
  )
}

const TABS = ['general', 'autonomy', 'budgets', 'prompts', 'repositories'] as const
type Tab = (typeof TABS)[number]

/** The open tab lives in the URL hash (#autonomy), so a link or a reload keeps it. */
function tabFromHash(): Tab {
  const h = typeof window === 'undefined' ? '' : window.location.hash.slice(1)
  return (TABS as readonly string[]).includes(h) ? (h as Tab) : 'general'
}

export function SettingsPage() {
  const [tab, setTab] = useState<Tab>(tabFromHash)
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto grid max-w-6xl content-start gap-5 px-4 py-6 md:px-8">
        <PageHeader
          title="Settings"
          description="Delivery and the constitution, how much the organization decides by itself, its budgets, and the prompts it uses."
        />
        <Tabs
          value={tab}
          onValueChange={(v) => {
            const next = v as Tab
            setTab(next)
            window.history.replaceState(null, '', next === 'general' ? window.location.pathname : `#${next}`)
          }}
        >
          <TabsList className="max-w-full overflow-x-auto">
            <TabsTrigger value="general">General</TabsTrigger>
            <TabsTrigger value="autonomy">Autonomy</TabsTrigger>
            <TabsTrigger value="budgets">Budgets</TabsTrigger>
            <TabsTrigger value="prompts">Prompts</TabsTrigger>
            <TabsTrigger value="repositories">Repositories</TabsTrigger>
          </TabsList>
          <TabsContent value="general" className="pt-3">
            <GeneralTab />
          </TabsContent>
          <TabsContent value="autonomy" className="pt-3">
            <AutonomyTab />
          </TabsContent>
          <TabsContent value="budgets" className="pt-3">
            <BudgetsTab />
          </TabsContent>
          <TabsContent value="prompts" className="pt-3">
            <PromptsTab />
          </TabsContent>
          <TabsContent value="repositories" className="pt-3">
            <ReposTab />
          </TabsContent>
        </Tabs>
      </div>
    </div>
  )
}

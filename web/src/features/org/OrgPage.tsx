import { useQuery } from '@tanstack/react-query'
import { Background, Controls, MiniMap, ReactFlow, type Node } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { useEffect, useMemo, useState } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { useLive } from '@/features/live/LiveContext'
import { api, type RoleActivity, type Task } from '@/lib/api'
import { eventText } from '@/lib/events'
import { buildGraph, layout, NODE_H, NODE_W, type CardData } from './layout'
import { messageEdges } from './messages'
import { FounderNode, RoleCardBody, RoleNode, type CardInfo } from './RoleCard'
import { RoleDrawer } from './RoleDrawer'

const nodeTypes = { role: RoleNode, founder: FounderNode }

function Ticker({ events }: { events: ReturnType<typeof useLive>['ticker'] }) {
  const recent = events.slice(-3).reverse()
  return (
    <div role="log" aria-label="Activity" aria-live="polite" aria-relevant="additions" className="flex h-10 items-center gap-4 overflow-hidden border-t px-4 text-xs text-muted-foreground max-md:fixed max-md:inset-x-0 max-md:bottom-0 max-md:bg-background">
      {recent.length === 0 ? <span>No activity yet. Assign a task to the CEO to see it here.</span> : recent.map((e) => (
        <span key={e.seq} className="truncate">{eventText(e)}</span>
      ))}
    </div>
  )
}

const RUNNING = ['running', 'verifying']

/** Per role: activity row and the most recently updated running task. */
export function cardInfo(activity: RoleActivity[] | undefined, tasks: Task[] | undefined): Map<string, CardInfo> {
  const out = new Map<string, CardInfo>()
  for (const a of activity ?? []) out.set(a.slug, { activity: a })
  const running = (tasks ?? []).filter((t) => RUNNING.includes(t.status)).sort((a, b) => b.updated_at.localeCompare(a.updated_at))
  for (const t of running) {
    const cur = out.get(t.assignee) ?? {}
    if (!cur.task) out.set(t.assignee, { ...cur, task: t })
  }
  return out
}

/** A clock that ticks each second only while something is running (elapsed times move). */
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const t = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(t)
  }, [active])
  return now
}

export function OrgPage() {
  const roles = useQuery({ queryKey: ['roles'], queryFn: api.roles })
  const activity = useQuery({ queryKey: ['roles', 'activity'], queryFn: api.rolesActivity, refetchInterval: 60_000 })
  const tasks = useQuery({ queryKey: ['tasks'], queryFn: api.tasks })
  const now = useNow(Boolean(activity.data?.some((a) => a.state === 'working')))
  const info = useMemo(() => {
    const m = cardInfo(activity.data, tasks.data)
    for (const [slug, i] of m) m.set(slug, { ...i, now })
    return m
  }, [activity.data, tasks.data, now])
  const [selected, setSelected] = useState<string | null>(null)
  const [laidOut, setLaidOut] = useState<Node<CardData>[]>([])
  const { ticker, pulses } = useLive()
  const graph = useMemo(() => buildGraph(roles.data ?? []), [roles.data])
  useEffect(() => {
    if (!roles.data?.length) return
    let live = true
    void layout(graph.nodes, graph.edges).then((n) => live && setLaidOut(n))
    return () => {
      live = false
    }
  }, [graph, roles.data])

  const nodes = useMemo(
    () =>
      laidOut.map((n) =>
        n.type === 'role' && 'role' in n.data
          ? { ...n, data: { ...n.data, onOpen: setSelected, info: info.get(n.data.role.slug) } }
          : n,
      ),
    [laidOut, info],
  )
  // the canvas takes the graph's proportions, so it fits the content instead of leaving empty space
  const bounds = useMemo(() => {
    if (!laidOut.length) return null
    const xs = laidOut.map((n) => n.position.x)
    const ys = laidOut.map((n) => n.position.y)
    return { w: Math.max(...xs) - Math.min(...xs) + NODE_W, h: Math.max(...ys) - Math.min(...ys) + NODE_H }
  }, [laidOut])

  const edges = useMemo(() => messageEdges(graph.edges, pulses), [graph.edges, pulses])
  const escalating = new Set(pulses.filter((p) => p.escalation).map((p) => p.from))

  if (roles.isPending) return <Skeleton className="m-4 h-64" />
  if (roles.isError)
    return (
      <div className="p-4">
        <Alert variant="destructive" role="alert">
          <AlertDescription>
            Could not load the organization: {roles.error.message}{' '}
            <Button size="sm" variant="outline" onClick={() => void roles.refetch()}>
              Try again
            </Button>
          </AlertDescription>
        </Alert>
      </div>
    )
  if (!roles.data.length)
    return <p className="p-6 text-muted-foreground">No roles yet. Add role cards to roles/ and restart the API.</p>

  const loadNote =
    activity.isError || tasks.isError ? (
      <p role="alert" className="text-sm text-status-blocked">
        Couldn't load what roles are doing.{' '}
        <button
          type="button"
          className="underline underline-offset-4"
          onClick={() => {
            void activity.refetch()
            void tasks.refetch()
          }}
        >
          Try again
        </button>
      </p>
    ) : null

  return (
    <>
      {/* Phone and screen-reader friendly list of the same data. */}
      <div className="h-full overflow-y-auto p-4 pb-14 md:hidden">
      <h1 className="text-page mb-3">Org chart</h1>
      {loadNote && <div className="mb-3">{loadNote}</div>}
      <ul aria-label="Roles" className="space-y-2">
        {roles.data.map((r) => (
          <li key={r.slug}>
            <button
              type="button"
              onClick={() => setSelected(r.slug)}
              className={`w-full rounded-lg border bg-card p-3 text-left focus-visible:outline-2 focus-visible:outline-ring ${escalating.has(r.slug) ? 'escalating' : ''}`}
            >
              <RoleCardBody role={r} info={info.get(r.slug)} full />
              <span className="sr-only">Open role card</span>
            </button>
          </li>
        ))}
      </ul>
      </div>
      <div className="hidden h-[calc(100%-2.5rem)] flex-col md:flex">
        <div className="flex items-baseline justify-between px-5 pt-5">
          <h1 className="text-page">Org chart</h1>
          <p className="text-xs text-muted-foreground">Select a role for its card, route and usage.</p>
        </div>
        {loadNote && <div className="px-5 pt-2">{loadNote}</div>}
        {bounds && (
          <div
            className="mx-auto max-h-full min-h-0 w-full max-w-6xl"
            style={{ aspectRatio: `${bounds.w + 96} / ${bounds.h + 96}` }}
            data-testid="org-chart"
          >
            <ReactFlow
              aria-label="Organization chart. Each role is a button that opens its card."
              nodes={nodes}
              edges={edges}
              nodeTypes={nodeTypes}
              fitView
              fitViewOptions={{ padding: 0.08, maxZoom: 1.1 }}
              nodesDraggable={false}
              nodesConnectable={false}
              minZoom={0.3}
              proOptions={{ hideAttribution: true }}
            >
              <Background gap={24} size={1} color="var(--border)" />
              <Controls showInteractive={false} />
              {laidOut.length > 12 && (
                <MiniMap
                  pannable
                  zoomable
                  ariaLabel="Organization minimap"
                  style={{ width: 120, height: 80 }}
                  bgColor="var(--card)"
                  nodeColor="var(--border)"
                  maskColor="color-mix(in oklch, var(--background) 60%, transparent)"
                />
              )}
            </ReactFlow>
          </div>
        )}
      </div>
      <Ticker events={ticker} />
      <RoleDrawer slug={selected} onClose={() => setSelected(null)} />
    </>
  )
}

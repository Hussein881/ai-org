import { ChevronUp, ScrollText } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { Background, Controls, MiniMap, ReactFlow, ViewportPortal, type Node } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { useGSAP } from '@gsap/react'
import gsap from 'gsap'
import { useCallback, useEffect, useMemo, useRef, useState, useId } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { useLive } from '@/features/live/LiveContext'
import { api, type RoleActivity, type Task } from '@/lib/api'
import { eventText } from '@/lib/events'
import { FlowEdge } from './FlowEdge'
import { buildGraph, layout, NODE_H, NODE_W, type CardData } from './layout'
import { CONVO_MS, messageEdges, pairKey, type Convo } from './messages'
import { useCountTween, useOrgEntrance, useSparkPlayer } from './motion'
import { resolveSparks } from './sparks'
import { FounderNode, RoleCardBody, RoleNode, type CardInfo } from './RoleCard'
import { RoleDrawer } from './RoleDrawer'
import { TransactionLog } from './TransactionLog'
import { ConvoBubble } from './ConvoBubble'
import { useSpot } from './convoSpots'
import type { ConvoView } from './messages'
import { RoleIcon } from './roleIcon'
import { stateOf } from './roleState'

const nodeTypes = { role: RoleNode, founder: FounderNode }
const edgeTypes = { flow: FlowEdge }

/** The live feed under the chart: the newest events, the latest sliding in from the left. */
function Ticker({ events }: { events: ReturnType<typeof useLive>['ticker'] }) {
  const recent = events.slice(-4).reverse()
  const ref = useRef<HTMLDivElement>(null)
  const newest = recent[0]?.seq
  useGSAP(
    () => {
      if (newest === undefined) return
      const mm = gsap.matchMedia()
      mm.add('(prefers-reduced-motion: no-preference)', () => {
        const first = ref.current?.querySelector('.feed-item')
        if (first) gsap.from(first, { x: -24, autoAlpha: 0, duration: 0.45, ease: 'power3.out' })
      })
      return () => mm.revert()
    },
    { scope: ref, dependencies: [newest] },
  )
  return (
    <div
      ref={ref}
      role="log"
      aria-label="Activity"
      aria-live="polite"
      aria-relevant="additions"
      className="flex h-11 items-center gap-2 overflow-hidden border-t bg-card/60 px-4 text-xs text-muted-foreground backdrop-blur max-md:fixed max-md:inset-x-0 max-md:bottom-0 max-md:bg-background"
    >
      <span className="org-live-dot shrink-0" aria-hidden />
      <span className="shrink-0 font-medium text-foreground">Live</span>
      {recent.length === 0 ? (
        <span className="truncate">No activity yet. Assign a task to the CEO to see it here.</span>
      ) : (
        recent.map((e, i) => {
          return (
            <span key={e.seq} className={`feed-item flex min-w-0 items-center gap-1.5 rounded-full border bg-background px-2.5 py-1 ${i === 0 ? 'text-foreground' : 'max-lg:hidden'}`}>
              <RoleIcon slug={e.actor} className="size-3.5 shrink-0" />
              <span className="truncate">{eventText(e)}</span>
            </span>
          )
        })
      )}
    </div>
  )
}

/** "3 working · 1 waiting · 7 idle", each count tweening when it changes. */
function Count({ n, label, status }: { n: number; label: string; status: string }) {
  const ref = useRef<HTMLSpanElement>(null)
  useCountTween(ref, n)
  return (
    <span className={`org-pill org-pill-${status}`}>
      <span aria-hidden className="org-pill-dot" />
      <span ref={ref} className="inline-block tabular-nums font-semibold">{n}</span> {label}
    </span>
  )
}

function Legend() {
  const item = (cls: string, text: string) => (
    <span className="flex items-center gap-1.5">
      <span aria-hidden className={`org-legend ${cls}`} />
      {text}
    </span>
  )
  return (
    <div className="flex flex-wrap items-center gap-3 text-[11px] text-muted-foreground">
      {item('org-legend-request', 'Request (moving dot)')}
      {item('org-legend-message', 'Message')}
      {item('org-legend-handoff', 'Task handoff')}
      {item('org-legend-escalation', 'Escalation')}
    </div>
  )
}

/** One conversation's bubble at the middle of its line: the cloud just above it, the open thread
 *  hanging below so the chart never cuts its header. Keyed by pair, so it is never rebuilt while
 *  the conversation lasts (S25). */
function ConvoSpot({ c }: { c: ConvoView }) {
  const spot = useSpot(c.key)
  if (!spot) return null
  return (
    <div
      className="absolute top-0 left-0"
      style={{
        transform: c.open ? `translate(-50%, 0) translate(${spot.x}px, ${spot.y + 8}px)` : `translate(-50%, -100%) translate(${spot.x}px, ${spot.y - 6}px)`,
        zIndex: c.open ? 30 : 10,
      }}
    >
      <ConvoBubble c={c} />
    </div>
  )
}

const LOG_KEY = 'aiorg.org.log'

/** The collapsible transaction log under the chart (S25): closed by default, remembers its state;
 *  open, it lists every event and each row opens to the event's full details. */
function OrgLog({ className = '' }: { className?: string }) {
  const panelId = useId() // the page mounts a phone and a desktop copy: ids must differ
  const [open, setOpen] = useState(() => localStorage.getItem(LOG_KEY) === 'open')
  const toggle = () =>
    setOpen((o) => {
      localStorage.setItem(LOG_KEY, o ? 'closed' : 'open')
      return !o
    })
  return (
    <section aria-label="Transaction log" className={`rounded-xl border bg-card shadow-xs ${className}`}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={toggle}
        className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-sm font-medium hover:bg-muted/50 focus-visible:outline-2 focus-visible:outline-ring"
      >
        <ScrollText aria-hidden className="size-4 text-muted-foreground" />
        Transaction log
        <span className="text-xs font-normal text-muted-foreground max-sm:hidden">every event, newest first; open one for its details</span>
        <ChevronUp aria-hidden className={`ml-auto size-4 text-muted-foreground transition-transform ${open ? '' : 'rotate-180'}`} />
      </button>
      {open && (
        <div id={panelId} className="max-h-[38vh] overflow-y-auto border-t">
          <TransactionLog />
        </div>
      )}
    </section>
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

/** Conversations seen on the chart: each message or escalation (not a task handoff) opens or
 *  refreshes its pair's bubble; a bubble leaves CONVO_MS after the pair's last message unless open. */
function useConvos(pulses: ReturnType<typeof useLive>['pulses']) {
  const [convos, setConvos] = useState<Convo[]>([])
  const [openKey, setOpen] = useState<string | null>(null)
  const seen = useRef(new Set<string>())
  const openRef = useRef<string | null>(null)
  useEffect(() => {
    const fresh = pulses.filter((p) => !p.handoff && !seen.current.has(`${p.from}>${p.to}@${p.until}`))
    if (!fresh.length) return
    for (const p of fresh) seen.current.add(`${p.from}>${p.to}@${p.until}`)
    // keep only keys of pulses still live, so the set doesn't grow while the page stays open
    const live = new Set(pulses.map((p) => `${p.from}>${p.to}@${p.until}`))
    for (const k of seen.current) if (!live.has(k)) seen.current.delete(k)
    setConvos((cs) => {
      const next = new Map(cs.map((c) => [c.key, c]))
      for (const p of fresh) {
        const key = pairKey(p.from, p.to)
        const [a, b] = [p.from, p.to].sort() as [string, string]
        const prev = next.get(key)
        next.set(key, { key, a, b, from: p.from, to: p.to, at: Date.now(), escalation: p.escalation || Boolean(prev?.escalation) })
      }
      return [...next.values()]
    })
  }, [pulses])
  useEffect(() => {
    if (!convos.length) return
    const t = window.setInterval(() => {
      const cut = Date.now() - CONVO_MS
      setConvos((cs) => (cs.some((c) => c.at < cut && c.key !== openRef.current) ? cs.filter((c) => c.at >= cut || c.key === openRef.current) : cs))
    }, 5_000)
    return () => window.clearInterval(t)
  }, [convos.length])
  const setOpenKey = useCallback((k: string | null) => {
    openRef.current = k
    setOpen(k)
    if (k === null) setConvos((cs) => cs.map((c) => ({ ...c, at: Math.max(c.at, Date.now() - CONVO_MS + 10_000) }))) // a just-closed bubble lingers briefly
  }, [])
  return { convos, openKey, setOpenKey }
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
  const { ticker, pulses, sparks } = useLive()
  const chartRef = useRef<HTMLDivElement>(null)
  const [flowReady, setFlowReady] = useState(false)
  useOrgEntrance(chartRef, flowReady && laidOut.length > 0)
  const resolved = useMemo(() => {
    const assignee = new Map((tasks.data ?? []).map((t) => [t.id, t.assignee]))
    return resolveSparks(sparks, (id) => assignee.get(id))
  }, [sparks, tasks.data])
  useSparkPlayer(chartRef, resolved)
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

  const { convos, openKey, setOpenKey } = useConvos(pulses)
  const convoViews = useMemo(
    () => convos.map((c) => ({ ...c, open: c.key === openKey, onToggle: setOpenKey })),
    [convos, openKey, setOpenKey],
  )
  const edges = useMemo(() => messageEdges(graph.edges, pulses, convoViews), [graph.edges, pulses, convoViews])
  const escalating = new Set(pulses.filter((p) => p.escalation).map((p) => p.from))
  const counts = useMemo(() => {
    const c = { working: 0, waiting: 0, idle: 0 }
    for (const r of roles.data ?? []) {
      const st = stateOf(r, info.get(r.slug)?.activity).status
      if (st === 'working') c.working++
      else if (st === 'waiting' || st === 'blocked' || st === 'founder') c.waiting++
      else c.idle++
    }
    return c
  }, [roles.data, info])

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
      <OrgLog className="mt-4" />
      </div>
      <div className="hidden h-[calc(100%-2.5rem)] flex-col md:flex">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 pt-5">
          <h1 className="text-page">Org chart</h1>
          <div className="flex items-center gap-1.5" aria-label="Role states">
            <Count n={counts.working} label="working" status="working" />
            <Count n={counts.waiting} label="waiting" status="waiting" />
            <Count n={counts.idle} label="idle" status="idle" />
          </div>
          <div className="ml-auto flex flex-col items-end gap-1">
            <Legend />
            <p className="text-[11px] text-muted-foreground">Select a role for its work, plans, files, messages and log.</p>
          </div>
        </div>
        {loadNote && <div className="px-5 pt-2">{loadNote}</div>}
        {bounds && (
          <div
            ref={chartRef}
            className="org-canvas mx-auto max-h-full min-h-0 w-full max-w-6xl"
            style={{ aspectRatio: `${bounds.w + 96} / ${bounds.h + 96}` }}
            data-testid="org-chart"
          >
            <ReactFlow
              aria-label="Organization chart. Each role is a button that opens its card."
              nodes={nodes}
              edges={edges}
              nodeTypes={nodeTypes}
              edgeTypes={edgeTypes}
              onInit={() => setFlowReady(true)}
              fitView
              fitViewOptions={{ padding: 0.08, maxZoom: 1.1 }}
              nodesDraggable={false}
              nodesConnectable={false}
              minZoom={0.3}
              proOptions={{ hideAttribution: true }}
            >
              <Background gap={22} size={1.2} color="var(--org-grid)" />
              <ViewportPortal>
                {convoViews.map((c) => (
                  <ConvoSpot key={c.key} c={c} />
                ))}
              </ViewportPortal>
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
        <OrgLog className="mx-5 mt-2 mb-2 shrink-0" />
      </div>
      <Ticker events={ticker} />
      <RoleDrawer
        slug={selected}
        role={roles.data.find((r) => r.slug === selected)}
        info={selected ? info.get(selected) : undefined}
        onClose={() => setSelected(null)}
      />
    </>
  )
}

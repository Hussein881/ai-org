import { Handle, Position, type NodeProps } from '@xyflow/react'
import { UserRound } from 'lucide-react'
import type { Role, RoleActivity, Task } from '@/lib/api'
import { activityText } from '@/lib/events'
import { ago } from '@/lib/time'
import { NODE_H, NODE_W } from './layout'
import { RoleIcon } from './roleIcon'
import { metaText, stateOf } from './roleState'
import { statusOf } from './status'

export function StatusRing({ status, label }: { status: string; label?: string | null }) {
  const s = statusOf(status)
  return (
    <span
      role="img"
      aria-label={`Status: ${label ?? s.label}`}
      className={`inline-block size-3 shrink-0 rounded-full border-[3px] ${s.ring} ${status === 'working' ? 'motion-safe:animate-pulse' : ''}`}
    />
  )
}

export type CardInfo = { activity?: RoleActivity; task?: Task; now?: number }

/** What the role is doing: its running task, else its last activity, else nothing yet. */
export function doingText(role: Role, { activity, task }: CardInfo, now = Date.now()): string {
  if (task) return task.title
  if (activity?.task_title && activity.state !== 'idle') return activity.task_title
  if (activity?.last_event_kind && activity.last_event_at)
    return `Last: ${activityText(activity.last_event_kind)}, ${ago(activity.last_event_at, now)}`
  return role.status === 'working' ? 'Working' : 'No activity yet'
}

/** Status pill: a coloured dot and word; the dot breathes while the role works. */
function StatusPill({ status, label }: { status: string; label: string }) {
  return (
    <span role="img" aria-label={`Status: ${label}`} className={`org-pill org-pill-${status}`}>
      <span aria-hidden className="org-pill-dot" />
      {label}
    </span>
  )
}

/** `full` (the phone list) shows every running sub-step nested under the role; the canvas card has
 *  a fixed height, so it shows the first one and a count. */
export function RoleCardBody({ role, info = {}, full = false }: { role: Role; info?: CardInfo; full?: boolean }) {
  const calls = info.activity?.calls_today
  const { status, label } = stateOf(role, info.activity)
  const meta = metaText(info.activity, info.now)
  const subs = info.activity?.substeps ?? []
  const busy = Boolean(info.task) || status === 'working'
  const subText = (s: (typeof subs)[number]) => [s.label, s.step ?? s.title].join(' · ')
  const callsText = calls === undefined ? ' ' : `${calls} ${calls === 1 ? 'call' : 'calls'} today`
  const word = label ?? statusOf(status).label
  return (
    <>
      <div className="flex items-center gap-2.5">
        <span aria-hidden className={`org-avatar org-avatar-${status}`}>
          <RoleIcon slug={role.slug} className="size-4" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[15px] leading-tight font-semibold" title={role.name}>
            {role.name}
          </span>
          <span className="block truncate text-[11px] leading-tight text-muted-foreground capitalize">{role.department}</span>
        </span>
        {full && <StatusPill status={status} label={word} />}
      </div>
      <p className={`mt-2 truncate text-sm ${busy ? 'text-foreground' : 'text-muted-foreground'}`} title={doingText(role, info)}>
        {info.task && <span className="sr-only">Current task: </span>}
        {doingText(role, info)}
      </p>
      {full && meta && <p className="mt-1 text-xs text-muted-foreground tabular-nums">{meta}</p>}
      {full && subs.length > 0 && (
        <ul aria-label="Running sub-steps" className="mt-1 space-y-0.5 border-l pl-2 text-xs text-muted-foreground">
          {subs.map((s) => (
            <li key={s.task_id} className="truncate">
              {subText(s)}
            </li>
          ))}
        </ul>
      )}
      {full && subs.length === 0 && <p className="mt-1 truncate text-xs text-muted-foreground tabular-nums">{callsText}</p>}
      {!full && (
        <div className="mt-1.5 flex items-center gap-2">
          {subs.length > 0 ? (
            <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground" title={subs.map(subText).join('\n')}>
              ↳ {subText(subs[0]!)}
              {subs.length > 1 ? ` (+${subs.length - 1})` : ''}
            </span>
          ) : (
            <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground tabular-nums">{meta ?? callsText}</span>
          )}
          <StatusPill status={status} label={word} />
        </div>
      )}
    </>
  )
}

export function RoleNode({ data }: NodeProps) {
  const { role, onOpen, info } = data as { role: Role; onOpen?: (slug: string) => void; info?: CardInfo }
  const { status } = stateOf(role, info?.activity)
  return (
    // the wrapper holds the card plus the spark ring and label that GSAP plays (motion.ts)
    <div className="org-node relative" data-slug={role.slug} data-status={status} style={{ width: NODE_W, height: NODE_H }}>
      <span aria-hidden className="org-spark-ring" />
      <span aria-hidden className="org-spark-label" />
      <button
        type="button"
        onClick={() => onOpen?.(role.slug)}
        className={`org-card org-card-${status} relative size-full rounded-xl border bg-card p-3 text-left text-card-foreground focus-visible:outline-2 focus-visible:outline-ring`}
      >
        <Handle type="target" position={Position.Top} className="!opacity-0" />
        <RoleCardBody role={role} info={info} />
        <Handle type="source" position={Position.Bottom} className="!opacity-0" />
        {/* second target, for messages between peers; reporting lines use the first one */}
        <Handle id="msg-in" type="target" position={Position.Bottom} className="!opacity-0" />
      </button>
    </div>
  )
}

export function FounderNode() {
  return (
    <div
      style={{ width: NODE_W, height: 64 }}
      className="org-node org-founder flex items-center gap-3 rounded-xl px-3.5 text-primary-foreground"
      data-slug="founder"
    >
      <span aria-hidden className="grid size-9 place-items-center rounded-full bg-white/20 ring-1 ring-white/30">
        <UserRound className="size-4.5" />
      </span>
      <span className="leading-tight">
        <span className="block font-semibold">Founder</span>
        <span className="block text-[11px] opacity-80">Sets direction</span>
      </span>
      <span className="ml-auto rounded-full bg-white/20 px-2 py-0.5 text-[11px] font-medium">You</span>
      <Handle type="source" position={Position.Bottom} className="!opacity-0" />
    </div>
  )
}

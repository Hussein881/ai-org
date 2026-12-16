import { Handle, Position, type NodeProps } from '@xyflow/react'
import type { Role, RoleActivity, Task } from '@/lib/api'
import { activityText } from '@/lib/events'
import { ago } from '@/lib/time'
import { NODE_H, NODE_W } from './layout'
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

/** `full` (the phone list) shows every running sub-step nested under the role; the canvas card has
 *  a fixed height, so it shows the first one and a count. */
export function RoleCardBody({ role, info = {}, full = false }: { role: Role; info?: CardInfo; full?: boolean }) {
  const calls = info.activity?.calls_today
  const { status, label } = stateOf(role, info.activity)
  const meta = metaText(info.activity, info.now)
  const subs = info.activity?.substeps ?? []
  const busy = Boolean(info.task) || status === 'working'
  const subText = (s: (typeof subs)[number]) => [s.label, s.step ?? s.title].join(' · ')
  const callsText = calls === undefined ? ' ' : `${calls} ${calls === 1 ? 'call' : 'calls'} today`
  return (
    <>
      <div className="flex items-center gap-2">
        <StatusRing status={status} label={label} />
        <span className="truncate font-medium">{role.name}</span>
        <span className="ml-auto shrink-0 text-xs text-muted-foreground">{label ?? statusOf(status).label}</span>
      </div>
      <p className={`mt-2 truncate text-sm ${busy ? 'text-foreground' : 'text-muted-foreground'}`} title={doingText(role, info)}>
        {info.task && <span className="sr-only">Current task: </span>}
        {doingText(role, info)}
      </p>
      {full && meta && <p className="mt-1 text-xs text-muted-foreground tabular-nums">{meta}</p>}
      {full && subs.length > 0 ? (
        <ul aria-label="Running sub-steps" className="mt-1 space-y-0.5 border-l pl-2 text-xs text-muted-foreground">
          {subs.map((s) => (
            <li key={s.task_id} className="truncate">
              {subText(s)}
            </li>
          ))}
        </ul>
      ) : subs.length > 0 ? (
        <p className="mt-1 truncate text-xs text-muted-foreground" title={subs.map(subText).join('\n')}>
          ↳ {subText(subs[0]!)}
          {subs.length > 1 ? ` (+${subs.length - 1})` : ''}
        </p>
      ) : (
        <p className="mt-1 truncate text-xs text-muted-foreground tabular-nums">{full ? callsText : (meta ?? callsText)}</p>
      )}
    </>
  )
}

export function RoleNode({ data }: NodeProps) {
  const { role, onOpen, info } = data as { role: Role; onOpen?: (slug: string) => void; info?: CardInfo }
  return (
    <button
      type="button"
      onClick={() => onOpen?.(role.slug)}
      style={{ width: NODE_W, height: NODE_H }}
      className="rounded-lg border bg-card p-3 text-left text-card-foreground shadow-xs transition-colors hover:border-primary/60 focus-visible:outline-2 focus-visible:outline-ring"
    >
      <Handle type="target" position={Position.Top} className="!opacity-0" />
      <RoleCardBody role={role} info={info} />
      <Handle type="source" position={Position.Bottom} className="!opacity-0" />
      {/* second target, for messages between peers; reporting lines use the first one */}
      <Handle id="msg-in" type="target" position={Position.Bottom} className="!opacity-0" />
    </button>
  )
}

export function FounderNode() {
  return (
    <div
      style={{ width: NODE_W, height: 56 }}
      className="flex items-center gap-2 rounded-lg border border-primary/40 bg-card px-3 text-card-foreground"
    >
      <span aria-hidden className="size-3 rounded-full bg-primary" />
      <span className="font-medium">Founder</span>
      <span className="ml-auto text-xs text-muted-foreground">You</span>
      <Handle type="source" position={Position.Bottom} className="!opacity-0" />
    </div>
  )
}

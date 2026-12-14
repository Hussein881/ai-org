import { Handle, Position, type NodeProps } from '@xyflow/react'
import type { Role, RoleActivity, Task } from '@/lib/api'
import { activityText } from '@/lib/events'
import { ago } from '@/lib/time'
import { NODE_H, NODE_W } from './layout'
import { statusOf } from './status'

export function StatusRing({ status }: { status: string }) {
  const s = statusOf(status)
  return (
    <span
      role="img"
      aria-label={`Status: ${s.label}`}
      className={`inline-block size-3 shrink-0 rounded-full border-[3px] ${s.ring} ${status === 'working' ? 'motion-safe:animate-pulse' : ''}`}
    />
  )
}

export type CardInfo = { activity?: RoleActivity; task?: Task }

/** What the role is doing: its running task, else its last activity, else nothing yet. */
export function doingText(role: Role, { activity, task }: CardInfo, now = Date.now()): string {
  if (task) return task.title
  if (activity?.last_event_kind && activity.last_event_at)
    return `Last: ${activityText(activity.last_event_kind)}, ${ago(activity.last_event_at, now)}`
  return role.status === 'working' ? 'Working' : 'No activity yet'
}

export function RoleCardBody({ role, info = {} }: { role: Role; info?: CardInfo }) {
  const calls = info.activity?.calls_today
  return (
    <>
      <div className="flex items-center gap-2">
        <StatusRing status={role.status} />
        <span className="truncate font-medium">{role.name}</span>
        <span className="ml-auto shrink-0 text-xs text-muted-foreground">{statusOf(role.status).label}</span>
      </div>
      <p className={`mt-2 truncate text-sm ${info.task ? 'text-foreground' : 'text-muted-foreground'}`} title={doingText(role, info)}>
        {info.task && <span className="sr-only">Current task: </span>}
        {doingText(role, info)}
      </p>
      <p className="mt-1 text-xs text-muted-foreground tabular-nums">
        {calls === undefined ? ' ' : `${calls} ${calls === 1 ? 'call' : 'calls'} today`}
      </p>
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

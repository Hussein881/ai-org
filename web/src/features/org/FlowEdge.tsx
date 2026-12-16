import { BaseEdge, EdgeLabelRenderer, getBezierPath, getSmoothStepPath, type EdgeProps } from '@xyflow/react'
import { ConvoBubble } from './ConvoBubble'
import type { FlowData } from './messages'

const DOTS = 3
const DUR_S = 1.6

/** Reporting lines are quiet rounded steps. A live link brightens in its kind's colour (message,
 *  handoff, escalation) and a red request dot runs from sender to recipient, trailed by two smaller
 *  ones; a reply runs back the other way. With reduced motion the dots are hidden (CSS) and the
 *  coloured line alone shows the link. A conversation's chat bubble sits at the line's middle. */
export function FlowEdge(props: EdgeProps) {
  const { id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, style, label, markerEnd } = props
  const data = (props.data ?? {}) as FlowData
  const args = { sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition }
  const [path, labelX, labelY] =
    data.shape === 'curve' ? getBezierPath({ ...args, curvature: 0.5 }) : getSmoothStepPath({ ...args, borderRadius: 14 })
  const live = Boolean(data.kind)
  const colour = (style?.stroke as string | undefined) ?? 'var(--status-working)'
  return (
    <>
      {live && <path d={path} fill="none" stroke={colour} strokeWidth={8} strokeOpacity={0.16} className="flow-halo" />}
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        style={live ? { stroke: colour, strokeWidth: 2 } : { stroke: 'var(--org-line)', strokeWidth: 1.5 }}
      />
      {live && (
        <g className="flow-dots" aria-hidden>
          {Array.from({ length: DOTS }, (_, i) => (
            <circle key={i} r={i === 0 ? 5 : 3} fill="var(--org-request)" stroke="var(--card)" strokeWidth={i === 0 ? 1.5 : 0} opacity={i === 0 ? 1 : 0.5} className="flow-dot">
              <animateMotion
                dur={`${DUR_S}s`}
                begin={`${(i * DUR_S) / DOTS}s`}
                repeatCount="indefinite"
                path={path}
                keyPoints={data.reverse ? '1;0' : '0;1'}
                keyTimes="0;1"
                calcMode="linear"
              />
            </circle>
          ))}
        </g>
      )}
      {data.convo && (
        <EdgeLabelRenderer>
          <div
            className="absolute z-10"
            // the cloud sits just above the line; the open thread hangs below it so the chart edge never cuts its header
            style={{
              transform: data.convo.open
                ? `translate(-50%, 0) translate(${labelX}px, ${labelY + 8}px)`
                : `translate(-50%, -100%) translate(${labelX}px, ${labelY - 6}px)`,
              zIndex: data.convo.open ? 30 : 10,
            }}
          >
            <ConvoBubble c={data.convo} />
          </div>
        </EdgeLabelRenderer>
      )}
      {label && !data.convo && (
        <EdgeLabelRenderer>
          <div
            className="nodrag nopan pointer-events-none absolute rounded-full border bg-card px-2 py-0.5 text-[11px] font-semibold shadow-sm"
            style={{ transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`, borderColor: colour, color: colour }}
          >
            {label}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  )
}

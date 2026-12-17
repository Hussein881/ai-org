import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { ESCALATION_MS, MESSAGE_MS, pairKey, type Pulse } from '@/features/org/messages'
import { handoffOf, SPARK_MS, sparkOf, type Spark } from '@/features/org/sparks'
import type { OrgEvent } from '@/lib/api'

export type Conn = 'connecting' | 'live' | 'reconnecting'

/** One EventSource for the whole app. Events invalidate the matching queries and feed the ticker. */
export function useLiveEvents() {
  const qc = useQueryClient()
  const [ticker, setTicker] = useState<OrgEvent[]>([])
  const [conn, setConn] = useState<Conn>('connecting')
  const [pulses, setPulses] = useState<Pulse[]>([])
  const [sparks, setSparks] = useState<Spark[]>([])

  // a spark is a one-shot flash on a card; the list only feeds new ones to the chart, so trim it
  useEffect(() => {
    if (!sparks.length) return
    const timer = window.setTimeout(() => setSparks((x) => x.filter((s) => s.until > Date.now())), SPARK_MS + 50)
    return () => window.clearTimeout(timer)
  }, [sparks])

  // drop each pulse when it expires (they last different times)
  useEffect(() => {
    if (!pulses.length) return
    const next = Math.min(...pulses.map((p) => p.until))
    const timer = window.setTimeout(() => setPulses((x) => x.filter((p) => p.until > Date.now())), Math.max(next - Date.now(), 0) + 50)
    return () => window.clearTimeout(timer)
  }, [pulses])

  useEffect(() => {
    const es = new EventSource('/api/stream')
    es.onopen = () => {
      setConn('live')
      void qc.invalidateQueries() // anything may have changed before the stream started or while it was down
    }
    es.onerror = () => setConn('reconnecting') // EventSource retries by itself, sending Last-Event-ID
    // the Activity log and the org cards follow every event; a burst is refetched once
    let burst: number | undefined
    const refreshLive = () => {
      if (burst !== undefined) return
      burst = window.setTimeout(() => {
        burst = undefined
        void qc.invalidateQueries({ queryKey: ['activity'] })
        void qc.invalidateQueries({ queryKey: ['roles', 'activity'] })
        void qc.invalidateQueries({ queryKey: ['workspace'] }) // an open role panel (S25)
      }, 400)
    }
    es.addEventListener('aiorg', (m) => {
      const e = JSON.parse((m as MessageEvent<string>).data) as OrgEvent
      setTicker((t) => [...t.slice(-29), e])
      refreshLive()
      if (e.kind === 'run.step') void qc.invalidateQueries({ queryKey: ['task'] })
      if (e.kind === 'usage.recorded') {
        void qc.invalidateQueries({ queryKey: ['usage'] })
        void qc.invalidateQueries({ queryKey: ['role'] })
        void qc.invalidateQueries({ queryKey: ['roles', 'activity'] })
      }
      if (e.kind.startsWith('control.')) void qc.invalidateQueries({ queryKey: ['admin'] })
      if (e.kind === 'task.status') {
        void qc.invalidateQueries({ queryKey: ['dead-letter'] })
        void qc.invalidateQueries({ queryKey: ['admin'] })
      }
      if (e.kind === 'role.status') void qc.invalidateQueries({ queryKey: ['roles'] })
      if (e.kind === 'chat.reply') void qc.invalidateQueries({ queryKey: ['chat'] })
      if (e.kind === 'alert.created') void qc.invalidateQueries({ queryKey: ['alerts'] })
      if (e.kind === 'briefing.written') void qc.invalidateQueries({ queryKey: ['briefings'] })
      if (e.kind === 'constitution.version') void qc.invalidateQueries({ queryKey: ['constitution'] })
      if (e.kind.startsWith('task.') || e.kind.startsWith('run.')) {
        void qc.invalidateQueries({ queryKey: ['tasks'] })
        void qc.invalidateQueries({ queryKey: ['task'] }) // a step's blocked/waiting note follows other tasks
        // a plan request's CEO/CoS exchange is stored with its plan: ask again until it is there
        void qc.invalidateQueries({ queryKey: ['deliberation'], predicate: (q) => q.state.data == null })
      }
      if (e.kind === 'alert.created' || e.kind === 'approval.decided') void qc.invalidateQueries({ queryKey: ['approvals'] })
      const spark = sparkOf(e)
      if (spark) setSparks((x) => [...x.slice(-19), { ...spark, id: e.seq, until: Date.now() + SPARK_MS }])
      const handoff = handoffOf(e)
      if (handoff) {
        const pulse = { ...handoff, escalation: false, handoff: true, until: Date.now() + MESSAGE_MS }
        setPulses((x) => [...x.filter((y) => y.until > Date.now()), pulse])
      }
      if (e.kind === 'message') {
        const p = e.payload as { from?: string; to?: string; escalation?: boolean }
        if (p.from && p.to) {
          void qc.invalidateQueries({ queryKey: ['thread', pairKey(p.from, p.to)] }) // only that pair's bubble refetches
          const escalation = p.escalation === true
          const until = Date.now() + (escalation ? ESCALATION_MS : MESSAGE_MS)
          const pulse = { from: p.from, to: p.to, escalation, until }
          setPulses((x) => [...x.filter((y) => y.until > Date.now()), pulse])
        }
      }
    })
    return () => {
      window.clearTimeout(burst)
      es.close()
    }
  }, [qc])

  return { ticker, conn, pulses, sparks }
}

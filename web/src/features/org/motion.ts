import { useGSAP } from '@gsap/react'
import gsap from 'gsap'
import { useRef, type RefObject } from 'react'
import type { Spark } from './sparks'

gsap.registerPlugin(useGSAP)

const MOTION_OK = '(prefers-reduced-motion: no-preference)'
const motionOk = () => typeof window !== 'undefined' && window.matchMedia?.(MOTION_OK).matches !== false

/** One entrance when the chart first lays out: the founder drops in, then the roles rise in by
 *  layer (transform only, never opacity), then the reporting lines draw from manager to report. Users who prefer reduced motion
 *  get the chart as is (gsap.matchMedia reverts everything it made when the query stops matching). */
export function useOrgEntrance(scope: RefObject<HTMLElement | null>, ready: boolean) {
  useGSAP(
    () => {
      if (!ready) return
      const mm = gsap.matchMedia()
      mm.add(MOTION_OK, () => {
        // the canvas is display:none on phones, so check each target is there (GSAP warns otherwise)
        const root = scope.current
        const founder = root?.querySelectorAll('.org-founder') ?? []
        const roles = root?.querySelectorAll('.org-node[data-slug]:not(.org-founder)') ?? []
        const lines = root?.querySelectorAll('.react-flow__edge-path') ?? []
        if (!roles.length || !root?.offsetParent) return
        const tl = gsap.timeline({ defaults: { ease: 'power3.out', duration: 0.55 } })
        tl.addLabel('founder')
        if (founder.length) tl.from(founder, { y: -14, scale: 0.96, clearProps: 'transform' }, 'founder')
        tl.addLabel('roles', '-=0.25').from(
          roles,
          {
            // movement only, no fade: text keeps full contrast from the first frame (axe, S12)
            y: 18,
            scale: 0.94,
            ease: 'back.out(1.5)',
            stagger: { each: 0.06, from: 'start' },
            clearProps: 'transform',
          },
          'roles',
        )
        if (lines.length)
          tl.from(lines, { strokeDasharray: 600, strokeDashoffset: 600, duration: 0.9, ease: 'power2.inOut', clearProps: 'strokeDasharray,strokeDashoffset' }, 'roles+=0.2')
      })
      return () => mm.revert()
    },
    { scope, dependencies: [ready] },
  )
}

/** Plays each new spark once on its role's card: the card bumps, a ring ripples out and a word
 *  ("model call", "tool step", "new task") floats up and fades. With reduced motion only the word
 *  shows, fading in and out in place. */
export function useSparkPlayer(scope: RefObject<HTMLElement | null>, sparks: (Spark & { slug: string })[]) {
  const played = useRef(new Set<number>())
  const { contextSafe } = useGSAP({ scope })

  const play = contextSafe((s: Spark & { slug: string }) => {
    const root = scope.current
    const node = root?.querySelector<HTMLElement>(`.org-node[data-slug="${CSS.escape(s.slug)}"]`)
    if (!node) return
    const card = node.querySelector('.org-card')
    const ring = node.querySelector('.org-spark-ring')
    const label = node.querySelector<HTMLElement>('.org-spark-label')
    if (!card || !ring || !label) return
    label.textContent = s.label
    gsap.killTweensOf([card, ring, label])
    if (!motionOk()) {
      gsap.timeline().fromTo(label, { autoAlpha: 0 }, { autoAlpha: 1, duration: 0.2 }).to(label, { autoAlpha: 0, duration: 0.3 }, '+=0.9')
      return
    }
    gsap
      .timeline({ defaults: { ease: 'power2.out' } })
      .addLabel('hit')
      .fromTo(card, { scale: 1 }, { scale: 1.035, duration: 0.14, yoyo: true, repeat: 1, ease: 'power1.inOut', clearProps: 'transform' }, 'hit')
      .fromTo(ring, { scale: 0.96, autoAlpha: 0.9 }, { scale: 1.18, autoAlpha: 0, duration: 0.9 }, 'hit')
      .fromTo(label, { y: 6, autoAlpha: 0 }, { y: -6, autoAlpha: 1, duration: 0.35 }, 'hit')
      .to(label, { y: -18, autoAlpha: 0, duration: 0.45, ease: 'power1.in' }, 'hit+=1.1')
  })

  useGSAP(
    () => {
      for (const s of sparks) {
        if (played.current.has(s.id)) continue
        played.current.add(s.id)
        play(s)
      }
      if (played.current.size > 200) played.current = new Set(sparks.map((s) => s.id))
    },
    { scope, dependencies: [sparks] },
  )
}

/** Tweens a number shown in an element (the header counts), so a change reads as a change. */
export function useCountTween(ref: RefObject<HTMLElement | null>, value: number) {
  const last = useRef(value)
  useGSAP(
    () => {
      const el = ref.current
      if (!el) return
      const from = last.current
      last.current = value
      if (from === value || !motionOk()) {
        el.textContent = String(value)
        return
      }
      const box = { n: from }
      gsap.to(box, { n: value, duration: 0.5, ease: 'power2.out', onUpdate: () => (el.textContent = String(Math.round(box.n))) })
      gsap.fromTo(el, { y: value > from ? 6 : -6 }, { y: 0, duration: 0.4, clearProps: 'transform' }) // no fade: keeps contrast
    },
    { dependencies: [value] },
  )
}

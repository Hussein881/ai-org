import { createElement } from 'react'
import { Bot, ClipboardList, Code2, Crown, Gauge, Scale, ShieldCheck, Sparkles, UserRound, type LucideIcon } from 'lucide-react'

const BY_WORD: [RegExp, LucideIcon][] = [
  [/ceo|chief-exec/, Crown],
  [/chief-of-staff|staff/, ClipboardList],
  [/board|advisor/, Scale],
  [/qa|quality|review/, ShieldCheck],
  [/efficiency|ops|operations/, Gauge],
  [/engineering|director|cto/, Code2],
  [/coding|worker|agent/, Bot],
  [/research|growth|marketing/, Sparkles],
]

/** An icon that says at a glance what the role is; any other role gets a person. */
export function roleIcon(slug: string): LucideIcon {
  return BY_WORD.find(([re]) => re.test(slug))?.[1] ?? UserRound
}

/** The role's icon as an element (picking a component during render trips react-hooks/static-components). */
export function RoleIcon({ slug, className }: { slug: string; className?: string }) {
  return createElement(roleIcon(slug), { className, strokeWidth: 2, 'aria-hidden': true })
}

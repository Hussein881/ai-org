const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto', style: 'short' })

/** "just now", "5 min. ago", "3 hr. ago", "yesterday"; older than a week shows the date. */
export function ago(iso: string, now: number = Date.now()): string {
  const s = Math.round((new Date(iso).getTime() - now) / 1000)
  const a = Math.abs(s)
  if (Number.isNaN(s)) return ''
  if (a < 45) return 'just now'
  if (a < 3600) return rtf.format(Math.round(s / 60), 'minute')
  if (a < 86_400) return rtf.format(Math.round(s / 3600), 'hour')
  if (a < 7 * 86_400) return rtf.format(Math.round(s / 86_400), 'day')
  return new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

/** Full local timestamp, for title tooltips next to relative times. */
export const exact = (iso: string) => new Date(iso).toLocaleString()

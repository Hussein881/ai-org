import { useId, useState } from 'react'

/** Long text clamped to a few lines with a "Show more" toggle; short text shows as is. */
export function Expandable({ text, lines = 3, className = '' }: { text: string; lines?: 2 | 3 | 6; className?: string }) {
  const [open, setOpen] = useState(false)
  const id = useId()
  const long = text.length > lines * 90 || text.split('\n').length > lines
  const clamp = { 2: 'line-clamp-2', 3: 'line-clamp-3', 6: 'line-clamp-6' }[lines]
  return (
    <div className={className}>
      <p id={id} className={`whitespace-pre-wrap break-words ${long && !open ? clamp : ''}`}>
        {text}
      </p>
      {long && (
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen((o) => !o)}
          className="mt-0.5 text-xs font-medium text-primary underline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-ring"
        >
          {open ? 'Show less' : 'Show more'}
        </button>
      )}
    </div>
  )
}

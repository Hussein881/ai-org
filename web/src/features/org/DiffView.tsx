/** Kind of one unified-diff line, for colouring. */
export function diffLineKind(line: string): 'file' | 'hunk' | 'add' | 'del' | 'ctx' {
  if (line.startsWith('diff --git') || line.startsWith('+++') || line.startsWith('---') || line.startsWith('new file') || line.startsWith('index ')) return 'file'
  if (line.startsWith('@@')) return 'hunk'
  if (line.startsWith('+')) return 'add'
  if (line.startsWith('-')) return 'del'
  return 'ctx'
}

const CLS = {
  file: 'font-semibold text-foreground bg-muted/70',
  hunk: 'text-primary bg-primary/5',
  add: 'bg-status-ok/12 text-foreground',
  del: 'bg-status-blocked/10 text-foreground',
  ctx: 'text-muted-foreground',
} as const

/** A unified diff, coloured per line; scrolls inside its box. Text only (no HTML is rendered). */
export function DiffView({ diff, label }: { diff: string; label: string }) {
  const lines = diff.split('\n')
  return (
    <pre aria-label={label} tabIndex={0} className="max-h-96 overflow-auto rounded-md border bg-card text-[11.5px] leading-[1.45] focus-visible:outline-2 focus-visible:outline-ring">
      <code className="block min-w-fit">
        {lines.map((l, i) => (
          <span key={i} data-kind={diffLineKind(l)} className={`block px-3 whitespace-pre ${CLS[diffLineKind(l)]}`}>
            {l || ' '}
          </span>
        ))}
      </code>
    </pre>
  )
}

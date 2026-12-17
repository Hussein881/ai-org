type Kind = 'file' | 'hunk' | 'add' | 'del' | 'ctx'

/** Kind of each unified-diff line, for colouring. `---`/`+++` are file headers only before a file's
 *  first hunk; inside a hunk they are content (a removed `-- comment`), as in the server's counts. */
export function diffLineKinds(lines: string[]): Kind[] {
  let inHunk = false
  return lines.map((line) => {
    if (line.startsWith('diff --git')) {
      inHunk = false
      return 'file'
    }
    if (line.startsWith('@@')) {
      inHunk = true
      return 'hunk'
    }
    if (!inHunk) return 'file'
    if (line.startsWith('+')) return 'add'
    if (line.startsWith('-')) return 'del'
    return 'ctx'
  })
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
  const kinds = diffLineKinds(lines)
  return (
    <pre aria-label={label} tabIndex={0} className="max-h-96 overflow-auto rounded-md border bg-card text-[11.5px] leading-[1.45] focus-visible:outline-2 focus-visible:outline-ring">
      <code className="block min-w-fit">
        {lines.map((l, i) => (
          <span key={i} data-kind={kinds[i]} className={`block px-3 whitespace-pre ${CLS[kinds[i]!]}`}>
            {l || ' '}
          </span>
        ))}
      </code>
    </pre>
  )
}

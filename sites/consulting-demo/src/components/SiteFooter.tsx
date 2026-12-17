import { ArrowUp } from 'lucide-react'

export function SiteFooter() {
  return (
    <footer className="border-t border-border">
      <div className="mx-auto flex max-w-page flex-col gap-4 px-gutter py-8 text-sm text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
        <p>Acme AI Partners is a placeholder name. This is a demonstration page.</p>
        <a
          href="#top"
          className="inline-flex items-center gap-1 self-start rounded-sm py-1 transition-colors hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring"
        >
          <ArrowUp aria-hidden="true" className="size-4" />
          Back to top
        </a>
      </div>
    </footer>
  )
}

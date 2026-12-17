import { Menu, Moon, Sun, X } from 'lucide-react'
import { useState, type KeyboardEvent } from 'react'

import { Button } from '@/components/ui/button'
import { SECTIONS } from '@/sections'
import type { Theme } from '@/theme'

export function SiteHeader({ theme, onToggleTheme }: { theme: Theme; onToggleTheme: () => void }) {
  const [open, setOpen] = useState(false)
  const next: Theme = theme === 'dark' ? 'light' : 'dark'
  const ThemeIcon = next === 'dark' ? Moon : Sun
  const MenuIcon = open ? X : Menu

  const closeOnEscape = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key !== 'Escape' || !open) return
    setOpen(false)
    event.currentTarget.querySelector<HTMLButtonElement>('[aria-controls="site-nav"]')?.focus()
  }

  return (
    <header className="sticky top-0 z-10 border-b border-border bg-background" onKeyDown={closeOnEscape}>
      <div className="mx-auto flex h-(--header-height) max-w-page items-center gap-2 px-gutter">
        <a href="#top" className="mr-auto rounded-sm font-semibold focus-visible:outline-2 focus-visible:outline-ring">
          Acme AI Partners
        </a>
        {/* DOM order is the visual order, so keyboard focus follows what is on screen. */}
        <Button
          variant="outline"
          className="md:hidden"
          aria-label="Menu"
          aria-expanded={open}
          aria-controls="site-nav"
          onClick={() => setOpen(!open)}
        >
          <MenuIcon aria-hidden="true" className="size-4" />
        </Button>
        {/* One list for both layouts: a drop-down panel on phones, a row from md up. */}
        <nav
          id="site-nav"
          aria-label="Page sections"
          className={`${open ? 'block' : 'hidden'} absolute inset-x-0 top-full border-b border-border bg-background px-gutter py-2 md:static md:block md:border-0 md:p-0`}
        >
          <ul className="flex flex-col md:mr-4 md:flex-row md:gap-4">
            {SECTIONS.map(({ id, label }) => (
              <li key={id}>
                <a
                  href={`#${id}`}
                  onClick={() => setOpen(false)}
                  className="block rounded-sm py-2 text-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring"
                >
                  {label}
                </a>
              </li>
            ))}
          </ul>
        </nav>
        <Button variant="outline" aria-label={`Switch to ${next} mode`} onClick={onToggleTheme}>
          <ThemeIcon aria-hidden="true" className="size-4" />
        </Button>
      </div>
    </header>
  )
}

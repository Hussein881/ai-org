import { useEffect, useState } from 'react'

import { CaseStudies } from '@/case-studies/CaseStudies'
import { SiteFooter } from '@/components/SiteFooter'
import { SiteHeader } from '@/components/SiteHeader'
import { Demos } from '@/demos/Demos'
import { SECTIONS } from '@/sections'
import { applyTheme, initialTheme, saveTheme, type Theme } from '@/theme'

export function App() {
  const [theme, setTheme] = useState<Theme>(initialTheme)
  useEffect(() => applyTheme(theme), [theme])

  const toggle = () => {
    const next: Theme = theme === 'dark' ? 'light' : 'dark'
    saveTheme(next)
    setTheme(next)
  }

  return (
    <div id="top" className="flex min-h-svh flex-col">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-20 focus:rounded-lg focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground"
      >
        Skip to content
      </a>
      <SiteHeader theme={theme} onToggleTheme={toggle} />
      <main id="main" tabIndex={-1} className="mx-auto w-full max-w-page flex-1 px-gutter">
        <div className="py-section">
          <h1 className="max-w-3xl text-display font-semibold text-balance">
            Turn one manual engineering report into a working dashboard your team owns.
          </h1>
        </div>
        {SECTIONS.map(({ id, title }) => (
          <section key={id} id={id} aria-labelledby={`${id}-title`} className="border-t border-border py-section">
            <h2 id={`${id}-title`} className="text-title font-semibold">
              {title}
            </h2>
            {id === 'demos' && <Demos />}
            {id === 'case-studies' && <CaseStudies />}
          </section>
        ))}
      </main>
      <SiteFooter />
    </div>
  )
}

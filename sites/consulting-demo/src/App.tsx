import { useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { applyTheme, initialTheme, saveTheme, type Theme } from '@/theme'

export function App() {
  const [theme, setTheme] = useState<Theme>(initialTheme)
  useEffect(() => applyTheme(theme), [theme])

  const next: Theme = theme === 'dark' ? 'light' : 'dark'
  const toggle = () => {
    saveTheme(next)
    setTheme(next)
  }

  return (
    <div className="mx-auto max-w-3xl px-4">
      <header className="flex items-center justify-between gap-4 py-4">
        <span className="font-semibold">Acme AI Partners</span>
        <Button variant="outline" onClick={toggle}>
          Switch to {next} mode
        </Button>
      </header>
      <main className="py-12">
        <h1 className="text-3xl font-semibold text-balance">
          Turn one manual engineering report into a working dashboard your team owns.
        </h1>
      </main>
    </div>
  )
}

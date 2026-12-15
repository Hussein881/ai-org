import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api, type SkillEntry } from '@/lib/api'
import { SkillsPage } from './SkillsPage'

const skill = (over: Partial<SkillEntry>): SkillEntry => ({
  id: 'K9', name: 'good-skill', kind: 'skill', repo: 'a/b', commit: 'a'.repeat(40), installed: '2026-11-24',
  review: 'approved', note: 'markdown only', loadable: true, ...over,
})

const wrap = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <SkillsPage />
    </QueryClientProvider>,
  )
}
afterEach(() => vi.restoreAllMocks())

describe('SkillsPage', () => {
  it('shows the pin and review status, and flags what cannot be loaded', async () => {
    vi.spyOn(api, 'skills').mockResolvedValue([
      skill({}),
      skill({ name: 'new-skill', review: 'unreviewed', loadable: false, commit: 'main' }),
    ])
    wrap()
    const list = await screen.findByRole('list', { name: 'Skills' })
    const items = list.querySelectorAll('li')
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent('approved')
    expect(items[0]).toHaveTextContent('aaaaaaaaaaaa')
    expect(items[0]).not.toHaveTextContent('cannot be loaded')
    expect(items[1]).toHaveTextContent('unreviewed')
    expect(items[1]).toHaveTextContent('cannot be loaded')
  })

  it('says so when the registry cannot be read', async () => {
    vi.spyOn(api, 'skills').mockRejectedValue(new ApiError(503, 'The skills registry can\'t be read'))
    wrap()
    expect(await screen.findByRole('alert')).toHaveTextContent("can't be read")
  })
})

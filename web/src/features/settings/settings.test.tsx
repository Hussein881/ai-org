import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, evidenceHref } from '@/lib/api'
import { MarkdownPreview, SettingsPage } from './SettingsPage'

const wrap = (ui: React.ReactElement) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}
const constitution = { version: 2, text: '## Who I am\nfounder', source: 'founder', actor: 'f@x.io', created_at: '2026-12-01T06:30:00Z' }
const settings = { briefing_time: '06:30', timezone: 'UTC', quiet_start: '22:00', quiet_end: '06:30', quiet_enabled: true, ntfy_action_items: false, weekly_review_day: 6, weekly_review_time: '18:00' }
afterEach(() => vi.restoreAllMocks())

describe('SettingsPage', () => {
  it('saves a new constitution version and refuses one over the token limit', async () => {
    vi.spyOn(api, 'constitution').mockResolvedValue(constitution)
    vi.spyOn(api, 'notifySettings').mockResolvedValue(settings)
    vi.spyOn(api, 'constitutionVersions').mockResolvedValue([
      { version: 2, source: 'founder', actor: 'f@x.io', created_at: constitution.created_at },
      { version: 1, source: 'file', actor: 'founder-file', created_at: constitution.created_at },
    ])
    const save = vi.spyOn(api, 'saveConstitution').mockResolvedValue({ ...constitution, version: 3 })
    wrap(<SettingsPage />)
    const box = await screen.findByLabelText('Constitution text')
    expect(await screen.findByText(/from constitution\/founder.md/)).toBeInTheDocument()
    const button = screen.getByRole('button', { name: 'Save new version' })
    expect(button).toBeDisabled() // nothing changed yet
    await userEvent.type(box, ' and builder')
    await userEvent.click(button)
    expect(save).toHaveBeenCalledWith('## Who I am\nfounder and builder')
    await userEvent.clear(box)
    await userEvent.click(box)
    await userEvent.paste('x'.repeat(12100))
    expect(screen.getByRole('button', { name: 'Save new version' })).toBeDisabled()
    expect(screen.getByText(/4,034 \/ 4,000 tokens/)).toBeInTheDocument()
  })

  it('shows an error state when settings fail to load', async () => {
    vi.spyOn(api, 'constitution').mockRejectedValue(new Error('down'))
    vi.spyOn(api, 'notifySettings').mockRejectedValue(new Error('down'))
    wrap(<SettingsPage />)
    expect(await screen.findByText(/Couldn't load the constitution: down/)).toBeInTheDocument()
    expect(screen.getByText(/Couldn't load delivery settings: down/)).toBeInTheDocument()
  })
})

describe('evidenceHref', () => {
  it('sends tasks and briefings to their pages and everything else to the evidence view', () => {
    expect(evidenceHref('task', 't1')).toBe('/tasks/t1')
    expect(evidenceHref('briefing', 'b1')).toBe('/briefings/b1')
    expect(evidenceHref('model_usage', 'u/1')).toBe('/evidence/model_usage/u%2F1')
  })

  it('previews Markdown without rendering raw HTML or script URLs', () => {
    const md = '# Who I am\n\n- one\n- **two**\n\n<img src=x onerror="alert(1)"><script>alert(2)</script>\n\n[bad](javascript:alert(3))'
    const { container } = render(<MarkdownPreview text={md} />)
    expect(screen.getByRole('heading', { level: 1, name: 'Who I am' })).toBeInTheDocument()
    expect(screen.getAllByRole('listitem')).toHaveLength(2)
    expect(container.querySelector('img, script')).toBeNull()
    expect(container.innerHTML).not.toContain('onerror')
    expect(screen.getByText('bad').closest('a')?.getAttribute('href') ?? '').not.toContain('javascript')
  })

  it('shows an empty preview hint', () => {
    render(<MarkdownPreview text="  " />)
    expect(screen.getByText('Nothing to preview yet.')).toBeInTheDocument()
  })
})

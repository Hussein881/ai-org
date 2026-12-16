import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/lib/api'
import { AutonomyTab } from './AutonomyTab'
import { BudgetsTab } from './BudgetsTab'
import { PromptsTab } from './PromptsTab'

const wrap = (ui: React.ReactElement) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}
afterEach(() => vi.restoreAllMocks())

const floor = ['spend', 'secrets', 'root', 'delete_production_data', 'send_as_founder']
const budgets = {
  budgets: { max_review_rounds: 3, coder_max_turns: 30, coder_timeout_s: 900, parallel_coders: 2, cos_rounds: 1, route_overrides: {} },
  limits: {
    max_review_rounds: { min: 1, max: 3, default: 3 },
    coder_max_turns: { min: 5, max: 100, default: 30 },
    coder_timeout_s: { min: 60, max: 3600, default: 900 },
    parallel_coders: { min: 1, max: 4, default: 2 },
    cos_rounds: { min: 1, max: 2, default: 1 },
  },
  route_options: { 'qa.review': ['codex_cli:gpt-5.5', 'claude_cli:sonnet'] },
}

describe('AutonomyTab', () => {
  const levels = ['headless', 'risk_gated', 'approve_all']
  const health = (held: boolean) =>
    vi.spyOn(api, 'systemHealth').mockResolvedValue({
      snapshot: null,
      worker_alive: true,
      heartbeat_at: null,
      last_backup: null,
      last_restore_test: null,
      alerts: [],
      deploy: held ? { state: 'requested', last_state: 'rolled_back', held: true } : null,
    })
  it('shows the level and the hard floor, and saves a new level with auto-deploy kept', async () => {
    health(false)
    vi.spyOn(api, 'autonomy').mockResolvedValue({ level: 'headless', auto_deploy: true, levels, hard_floor: floor })
    const save = vi
      .spyOn(api, 'saveAutonomy')
      .mockResolvedValue({ level: 'risk_gated', auto_deploy: true, levels, hard_floor: floor })
    wrap(<AutonomyTab />)
    expect(await screen.findByRole('radio', { name: /Headless/ })).toBeChecked()
    expect(screen.getByText('Reading secrets')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /Deploy ai-org by itself/ })).toBeChecked()
    const button = screen.getByRole('button', { name: 'Save' })
    expect(button).toBeDisabled()
    await userEvent.click(screen.getByRole('radio', { name: /Risk gated/ }))
    await userEvent.click(button)
    expect(save).toHaveBeenCalledWith('risk_gated', true)
  })

  it('offers the save that releases a held deploy, with nothing changed', async () => {
    health(true)
    vi.spyOn(api, 'autonomy').mockResolvedValue({ level: 'headless', auto_deploy: true, levels, hard_floor: floor })
    const save = vi
      .spyOn(api, 'saveAutonomy')
      .mockResolvedValue({ level: 'headless', auto_deploy: true, levels, hard_floor: floor })
    wrap(<AutonomyTab />)
    expect(await screen.findByText(/new deploys wait/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(save).toHaveBeenCalledWith('headless', true)
  })

  it('turns auto-deploy off', async () => {
    health(false)
    vi.spyOn(api, 'autonomy').mockResolvedValue({ level: 'headless', auto_deploy: true, levels, hard_floor: floor })
    const save = vi
      .spyOn(api, 'saveAutonomy')
      .mockResolvedValue({ level: 'headless', auto_deploy: false, levels, hard_floor: floor })
    wrap(<AutonomyTab />)
    await userEvent.click(await screen.findByRole('checkbox', { name: /Deploy ai-org by itself/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(save).toHaveBeenCalledWith('headless', false)
  })
})

describe('BudgetsTab', () => {
  it('refuses an out-of-range value and saves a route override', async () => {
    vi.spyOn(api, 'budgets').mockResolvedValue(budgets)
    const save = vi.spyOn(api, 'saveBudgets').mockResolvedValue(budgets)
    wrap(<BudgetsTab />)
    const parallel = await screen.findByLabelText('Parallel agents')
    await userEvent.clear(parallel)
    await userEvent.type(parallel, '9')
    expect(screen.getByRole('button', { name: 'Save budgets' })).toBeDisabled()
    expect(screen.getByText('A value is out of range.')).toBeInTheDocument()
    await userEvent.clear(parallel)
    await userEvent.type(parallel, '3')
    await userEvent.selectOptions(screen.getByLabelText('qa.review'), 'claude_cli:sonnet')
    await userEvent.click(screen.getByRole('button', { name: 'Save budgets' }))
    expect(save).toHaveBeenCalledWith(
      expect.objectContaining({ parallel_coders: 3, route_overrides: { 'qa.review': 'claude_cli:sonnet' } }),
    )
  })

  it('shows an error state', async () => {
    vi.spyOn(api, 'budgets').mockRejectedValue(new Error('down'))
    wrap(<BudgetsTab />)
    expect(await screen.findByText(/Couldn't load the budgets: down/)).toBeInTheDocument()
  })
})

describe('PromptsTab', () => {
  it('edits a prompt, shows history with a diff, and resets to default', async () => {
    const at = '2026-12-16T06:30:00Z'
    vi.spyOn(api, 'prompts').mockResolvedValue([
      { key: 'qa', label: 'QA reviewer', version: 2, source: 'founder', actor: 'f@x.io', created_at: at, is_default: false },
    ])
    vi.spyOn(api, 'prompt').mockResolvedValue({
      key: 'qa',
      label: 'QA reviewer',
      current: { key: 'qa', label: 'QA reviewer', version: 2, source: 'founder', actor: 'f@x.io', created_at: at, is_default: false },
      text: 'Review it.',
      default_text: 'Review this change.',
      versions: [
        { version: 2, source: 'founder', actor: 'f@x.io', created_at: at },
        { version: 1, source: 'default', actor: 'system', created_at: at },
      ],
    })
    vi.spyOn(api, 'promptVersion').mockResolvedValue({
      key: 'qa',
      version: 1,
      source: 'default',
      actor: 'system',
      created_at: at,
      sha256: 'x',
      text: 'Review this change.',
      diff_vs_current: '--- v1\n+++ v2 (current)\n-Review this change.\n+Review it.',
    })
    const save = vi.spyOn(api, 'savePrompt').mockResolvedValue({
      key: 'qa', version: 3, source: 'founder', actor: 'f@x.io', created_at: at, sha256: 'y', text: 'Review it well.', diff_vs_current: '',
    })
    const reset = vi.spyOn(api, 'resetPrompt').mockResolvedValue({
      key: 'qa', version: 3, source: 'reset', actor: 'f@x.io', created_at: at, sha256: 'z', text: 'Review this change.', diff_vs_current: '',
    })
    wrap(<PromptsTab />)
    const box = await screen.findByLabelText('Prompt text')
    expect(screen.getByText('built-in default', { exact: false })).toBeInTheDocument()
    await userEvent.type(box, ' well')
    await userEvent.click(screen.getByRole('button', { name: 'Save new version' }))
    expect(save).toHaveBeenCalledWith('qa', 'Review it. well')
    const views = screen.getAllByRole('button', { name: 'View and diff' })
    await userEvent.click(views[1]!)
    expect(await screen.findByLabelText('Diff against the current version')).toHaveTextContent('+Review it.')
    await userEvent.click(screen.getByRole('button', { name: 'Reset to default' }))
    expect(reset).toHaveBeenCalledWith('qa')
  })
})

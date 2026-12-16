import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DeployCard } from '@/features/health/HealthPage'
import { RepoResultRow } from '@/features/tasks/EngineeringSection'
import { api, ApiError, type Repo } from '@/lib/api'
import { ReposTab } from './ReposTab'

const wrap = (ui: React.ReactElement) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}
afterEach(() => vi.restoreAllMocks())

const aiOrg: Repo = {
  id: '00000000-0000-4000-8000-0000000a1046',
  name: 'ai-org',
  remote_url: '/home/aiorg/ai-org',
  deploy_key_path: null,
  default_branch: 'main',
  install_cmd: 'uv sync --frozen',
  lint_cmd: 'uv run ruff check .',
  test_cmd: 'uv run pytest',
  merge_mode: 'local-merge',
  deploy_hook: true,
  enabled: true,
  is_ai_org: true,
  updated_at: '2026-12-16T10:00:00Z',
}

describe('ReposTab', () => {
  it('lists repositories and adds one', async () => {
    vi.spyOn(api, 'repos').mockResolvedValue([aiOrg])
    const create = vi.spyOn(api, 'createRepo').mockResolvedValue({ ...aiOrg, id: 'n', name: 'site', is_ai_org: false })
    wrap(<ReposTab />)
    const list = await screen.findByRole('list', { name: 'Repositories' })
    expect(within(list).getByText('ai-org')).toBeInTheDocument()
    expect(within(list).getByText('deploys itself')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Add repository' }))
    const form = screen.getByRole('form', { name: 'Add a repository' })
    expect(within(form).queryByLabelText(/Deploy after a merge/)).toBeNull() // only ai-org deploys itself
    // outside repos only get a PR (D-055): the result is not a choice
    expect(within(form).getByLabelText('Result')).toHaveValue('Open a pull request (never merged by the org)')
    await userEvent.type(within(form).getByLabelText(/^Name/), 'site')
    await userEvent.type(within(form).getByLabelText(/^Remote URL/), 'git@github.com:acme/site.git')
    await userEvent.type(within(form).getByLabelText(/^Deploy key path/), '  /home/aiorg/keys/site  ')
    await userEvent.type(within(form).getByLabelText(/^Test command/), 'npm test')
    await userEvent.click(within(form).getByRole('button', { name: 'Add repository' }))
    expect(create).toHaveBeenCalledWith(
      expect.objectContaining({
        name: 'site',
        remote_url: 'git@github.com:acme/site.git',
        deploy_key_path: '/home/aiorg/keys/site',
        test_cmd: 'npm test',
        merge_mode: 'pr',
        deploy_hook: false,
      }),
    )
  })

  it('shows a refusal and keeps ai-org merged locally', async () => {
    vi.spyOn(api, 'repos').mockResolvedValue([aiOrg])
    vi.spyOn(api, 'updateRepo').mockRejectedValue(new ApiError(422, 'only ai-org can deploy itself'))
    wrap(<ReposTab />)
    await userEvent.click(await screen.findByRole('button', { name: 'Edit ai-org' }))
    const form = screen.getByRole('form', { name: 'Edit ai-org' })
    expect(within(form).getByLabelText('Result')).toHaveAttribute('readonly')
    expect(within(form).getByLabelText('Result')).toHaveValue('Merge to the default branch after QA')
    expect(within(form).getByRole('checkbox', { name: /Deploy after a merge/ })).toBeChecked()
    await userEvent.click(within(form).getByRole('button', { name: 'Save repository' }))
    expect(await within(form).findByText(/Not saved: only ai-org can deploy itself/)).toBeInTheDocument()
  })

  it('shows a load error', async () => {
    vi.spyOn(api, 'repos').mockRejectedValue(new ApiError(500, 'boom'))
    wrap(<ReposTab />)
    expect(await screen.findByText(/Couldn't load repositories: boom/)).toBeInTheDocument()
  })
})

describe('DeployCard', () => {
  it('says nothing deployed yet', () => {
    render(<DeployCard dep={null} />)
    expect(screen.getByText(/No deploy yet/)).toBeInTheDocument()
  })

  it('shows a waiting deploy and the last rollback', () => {
    render(
      <DeployCard
        dep={{
          state: 'requested',
          waiting: 'a task is running',
          commit: 'abcdef1234567890',
          last_state: 'rolled_back',
          last_note: 'health check failed; rolled back',
          last_commit: '1234567890abcdef',
          last_finished_at: '2026-12-16T10:00:00Z',
          held: false,
        }}
      />,
    )
    const card = screen.getByLabelText('Last deploy')
    expect(within(card).getByText('Waiting to deploy')).toBeInTheDocument()
    expect(within(card).getByText('abcdef1234')).toBeInTheDocument()
    expect(within(card).getByText(/Waiting: a task is running/)).toBeInTheDocument()
    expect(within(card).getByText(/Rolled back/)).toBeInTheDocument()
    expect(within(card).getByText('health check failed; rolled back')).toBeInTheDocument()
  })
})

describe('RepoResultRow', () => {
  const dl = (ui: React.ReactElement) => render(<dl>{ui}</dl>)
  it('links a pull request', () => {
    dl(<RepoResultRow r={{ result: 'pr', pr_url: 'https://github.com/a/b/pull/1', commit: 'x', error: null }} />)
    expect(screen.getByRole('link', { name: 'Pull request' })).toHaveAttribute('href', 'https://github.com/a/b/pull/1')
  })
  it('shows the merged commit and a failure', () => {
    dl(<RepoResultRow r={{ result: 'merged', commit: 'a'.repeat(40) }} />)
    expect(screen.getByText('aaaaaaaaaa')).toBeInTheDocument()
    dl(<RepoResultRow r={{ result: 'error', error: 'push refused' }} />)
    expect(screen.getByText(/Result step failed: push refused/)).toBeInTheDocument()
  })
})

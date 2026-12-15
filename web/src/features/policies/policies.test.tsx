import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApprovalsPage } from '@/features/approvals/ApprovalsPage'
import { CorrectButton } from '@/features/corrections/CorrectButton'
import { ReviewsPage } from '@/features/reviews/ReviewsPage'
import { api, type Approval, type Policy } from '@/lib/api'
import { PoliciesPage } from './PoliciesPage'

vi.mock('@tanstack/react-router', () => ({ Link: ({ children }: { children: React.ReactNode }) => <a href="#x">{children}</a> }))

const version = (n: number, extra: Partial<Policy['versions'][number]> = {}) => ({
  id: `v${n}`, key: 'briefing', version: n, body: `quota_min_pct: ${n * 10}\n`, reason: `reason ${n}`,
  diff: `--- briefing v${n - 1}\n+++ briefing v${n}\n-quota_min_pct: ${(n - 1) * 10}\n+quota_min_pct: ${n * 10}\n`,
  author: 'chief-of-staff', approved_by: 'founder (correction #abc)', correction_id: 'c1', proposal_id: null, reverted_to: null,
  created_at: '2026-12-14T00:00:00Z', ...extra,
})
const policy: Policy = {
  key: 'briefing', title: 'Briefing', version: 2, body: 'quota_min_pct: 20\n', versions: [version(2), version(1)],
}

const wrap = (ui: React.ReactElement) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}
afterEach(() => vi.restoreAllMocks())

describe('PoliciesPage', () => {
  it('shows each version with its diff and reverts one after a confirmation', async () => {
    vi.spyOn(api, 'policies').mockResolvedValue([policy])
    vi.spyOn(api, 'corrections').mockResolvedValue([])
    const revert = vi.spyOn(api, 'revertPolicy').mockResolvedValue(policy)
    wrap(<PoliciesPage />)
    const card = (await screen.findByRole('heading', { name: 'Briefing' })).closest('details') as HTMLElement
    expect(card).toHaveTextContent('v2')
    expect(card).toHaveTextContent('From your correction, drafted by chief-of-staff')
    expect(within(card).getAllByLabelText('Changes in this version')[0]).toHaveTextContent('+quota_min_pct: 20')
    // the current version has no revert button; the older one does
    expect(within(card).getAllByRole('button', { name: /^Revert/ })).toHaveLength(1)
    card.setAttribute('open', '')
    await userEvent.click(within(card).getByRole('button', { name: 'Revert Briefing to version 1' }))
    const dialog = await screen.findByRole('alertdialog')
    expect(dialog).toHaveTextContent('Nothing is deleted')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Revert' }))
    expect(revert).toHaveBeenCalledWith('briefing', 1)
  })

  it('lists corrections with their outcome and retries a failed one', async () => {
    vi.spyOn(api, 'policies').mockResolvedValue([])
    vi.spyOn(api, 'corrections').mockResolvedValue([
      { id: 'c1', text: 'quota is noise', target_kind: 'briefing_item', target_id: 'i1', status: 'failed', policy_key: null, version_id: null, note: 'The draft was rejected: x', created_at: '2026-12-14T00:00:00Z', updated_at: '2026-12-14T00:00:00Z' },
    ])
    const retry = vi.spyOn(api, 'retryCorrection').mockResolvedValue({} as never)
    wrap(<PoliciesPage />)
    expect(await screen.findByText('quota is noise')).toBeInTheDocument()
    expect(screen.getByText(/could not be applied/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(retry).toHaveBeenCalledWith('c1')
  })

  it('says so when policies fail to load', async () => {
    vi.spyOn(api, 'policies').mockRejectedValue(new Error('boom'))
    vi.spyOn(api, 'corrections').mockResolvedValue([])
    wrap(<PoliciesPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load policies: boom')
  })
})

describe('CorrectButton', () => {
  it('will not send an empty correction and sends the target with the text', async () => {
    const create = vi.spyOn(api, 'createCorrection').mockResolvedValue({} as never)
    wrap(<CorrectButton kind="briefing_item" targetId="i1" subject="the briefing item" />)
    await userEvent.click(screen.getByRole('button', { name: 'Correct this: the briefing item' }))
    const dialog = await screen.findByRole('alertdialog')
    const send = within(dialog).getByRole('button', { name: 'Send correction' })
    expect(send).toBeDisabled()
    await userEvent.type(within(dialog).getByLabelText('Your correction'), '  drop quota  ')
    await userEvent.click(send)
    expect(create).toHaveBeenCalledWith({ text: 'drop quota', target_kind: 'briefing_item', target_id: 'i1' })
    expect(await within(dialog).findByText(/drafting a policy change/)).toBeInTheDocument()
  })

  it('shows the server error and keeps the text', async () => {
    vi.spyOn(api, 'createCorrection').mockRejectedValue(new Error('say what is wrong'))
    wrap(<CorrectButton kind="decision" targetId="a1" subject="x" />)
    await userEvent.click(screen.getByRole('button', { name: /^Correct this/ }))
    await userEvent.type(await screen.findByLabelText('Your correction'), 'nope')
    await userEvent.click(screen.getByRole('button', { name: 'Send correction' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('say what is wrong')
    expect(screen.getByLabelText('Your correction')).toHaveValue('nope')
  })
})

describe('weekly review in the approvals queue', () => {
  const proposal: Approval = {
    id: 'p1', kind: 'proposal', title: 'Quieter quota', summary: 'Quota is routine.', risk: 'medium', status: 'pending',
    reason: null, requested_by: 'chief-of-staff', decided_by: null, decided_at: null, created_at: '2026-12-14T00:00:00Z',
    plan: null, review_id: 'r1', policy: 'briefing', policy_body: 'quota_min_pct: 70\n',
  }

  it('shows a proposal with the policy it would write and approves it', async () => {
    vi.spyOn(api, 'approvals').mockResolvedValue([proposal])
    const decide = vi.spyOn(api, 'decideApproval').mockResolvedValue({ ...proposal, status: 'approved' })
    wrap(<ApprovalsPage />)
    const card = await screen.findByRole('article', { name: 'Quieter quota' })
    expect(card).toHaveTextContent('Weekly review proposal')
    expect(card).toHaveTextContent('quota_min_pct: 70')
    await userEvent.click(screen.getByRole('button', { name: 'Approve: Quieter quota' }))
    const dialog = await screen.findByRole('alertdialog')
    expect(dialog).toHaveTextContent('new version of the briefing policy')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Approve proposal' }))
    expect(decide).toHaveBeenCalledWith('p1', 'approve', '')
  })

  it('shows a drafted Constitution line for the founder to read before it is added', async () => {
    const line: Approval = {
      ...proposal, id: 'p2', title: 'Add a line to the Constitution', summary: 'From your correction: be brief', review_id: null,
      policy: null, policy_body: null, constitution_line: 'Prefer short answers.',
    }
    vi.spyOn(api, 'approvals').mockResolvedValue([line])
    wrap(<ApprovalsPage />)
    const card = await screen.findByRole('article', { name: 'Add a line to the Constitution' })
    expect(card).toHaveTextContent('From your correction')
    expect(card).toHaveTextContent('Prefer short answers.')
    await userEvent.click(screen.getByRole('button', { name: /^Approve:/ }))
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('Constitution, which every agent reads')
  })

  it('renders the review page with its proposals and a link to decide', async () => {
    vi.spyOn(api, 'reviews').mockResolvedValue([
      {
        id: 'r1', week_start: '2026-12-13', trigger: 'scheduler', status: 'written', created_at: '2026-12-13T18:05:00Z', note: null,
        summary: '# Weekly review 06 Dec to 13 Dec 2026\n\nQuality slipped.\n\n## Numbers\n- QA: 3 review round(s), 2 failed (67%).\n\n## Proposed improvements\n1. **Quieter quota**: routine.',
        metrics: {},
        proposals: [{ approval_id: 'p1', title: 'Quieter quota', rationale: 'r', status: 'pending', policy: 'briefing', body: 'x', reason: null }],
      },
    ])
    wrap(<ReviewsPage />)
    expect(await screen.findByRole('heading', { name: 'Weekly review 06 Dec to 13 Dec 2026' })).toBeInTheDocument()
    expect(screen.getByText(/2 failed \(67%\)/)).toBeInTheDocument()
    expect(screen.getByText('waiting for you')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Decide in Approvals' })).toBeInTheDocument()
  })

  it('shows an empty state before the first review', async () => {
    vi.spyOn(api, 'reviews').mockResolvedValue([])
    wrap(<ReviewsPage />)
    expect(await screen.findByText(/No review yet/)).toBeInTheDocument()
  })
})

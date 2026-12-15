import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, type Approval } from '@/lib/api'
import { ApprovalsPage } from './ApprovalsPage'

vi.mock('@tanstack/react-router', () => ({ Link: ({ children }: { children: React.ReactNode }) => <a href="#x">{children}</a> }))

const approval: Approval = {
  id: 'a1', kind: 'decision', title: 'Decide: Ship it', summary: 'Build it, then ship it.', risk: 'medium',
  status: 'pending', reason: null, requested_by: 'board-advisor', decided_by: null, decided_at: null,
  created_at: '2026-12-14T00:00:00Z',
  plan: {
    id: 'p1', request_task_id: 't1', status: 'awaiting_founder', change: 'minor', ceo_risk: 'low', risk: 'medium',
    risk_reasons: ['keyword: deploy'], board_verdict: 'strong_disagreement', board_rationale: 'This would be a serious mistake.',
    board_alternative: 'Try it in a test environment first.',
    tasks: [
      { key: 'a', title: 'Build it', description: '', assignee: 'engineering-director', depends_on: [] },
      { key: 'b', title: 'Ship it', description: '', assignee: 'engineering-director', depends_on: ['a'] },
    ],
  },
}

const wrap = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <ApprovalsPage />
    </QueryClientProvider>,
  )
}
afterEach(() => vi.restoreAllMocks())

describe('ApprovalsPage', () => {
  it('shows both sides of a disagreement and the tasks at stake', async () => {
    vi.spyOn(api, 'approvals').mockResolvedValue([approval])
    wrap()
    const card = await screen.findByRole('article', { name: 'Decide: Ship it' })
    expect(card).toHaveTextContent('CEO proposes')
    expect(card).toHaveTextContent('Board Advisor strongly disagrees')
    expect(card).toHaveTextContent('Try it in a test environment first.')
    expect(card).toHaveTextContent('after Build it')
  })

  it('shows what a department registration adds, and that it stays inactive', async () => {
    const dept = {
      ...approval, id: 'a2', kind: 'department', title: 'Add department: Fixture Lab', plan: null, department_id: 'd1',
      summary: 'Watches one fixture feed.',
    }
    vi.spyOn(api, 'approvals').mockResolvedValue([dept])
    vi.spyOn(api, 'departments').mockResolvedValue([
      {
        id: 'd1', slug: 'fixture-lab', name: 'Fixture Lab', purpose: 'p', roles: [{ id: 'fixture-lab-lead', name: 'Lab Lead', reports_to: 'ceo', summary: 'Runs it' }],
        sources: ['https://example.org/feed.xml'], schedule: 'daily 07:00 UTC', briefing_key: 'fixture_lab', briefing_title: 'Fixture lab',
        budget_usd_month: 20, backlog_ref: null, status: 'proposed', active: false, policy: {}, build_slice: null, approval_id: 'a2',
        proposed_by: 'f@x.io', decided_by: null, decided_at: null, created_at: '2026-12-15T00:00:00Z',
      },
    ])
    wrap()
    const card = await screen.findByRole('article', { name: 'Add department: Fixture Lab' })
    expect(card).toHaveTextContent('New department or project')
    await within(card).findByText(/Lab Lead/)
    expect(card).toHaveTextContent('budget $20/month')
    await userEvent.click(within(card).getByRole('button', { name: 'Approve: Add department: Fixture Lab' }))
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('stays inactive')
  })

  it('will not reject without a reason, and sends the one given', async () => {
    vi.spyOn(api, 'approvals').mockResolvedValue([approval])
    const decide = vi.spyOn(api, 'decideApproval').mockResolvedValue({ ...approval, status: 'rejected' })
    wrap()
    await userEvent.click(await screen.findByRole('button', { name: 'Reject: Decide: Ship it' }))
    const dialog = await screen.findByRole('alertdialog')
    const confirm = within(dialog).getByRole('button', { name: 'Reject plan' })
    expect(confirm).toBeDisabled()
    await userEvent.type(within(dialog).getByLabelText('Reason (required)'), '   ')
    expect(confirm).toBeDisabled()
    await userEvent.type(within(dialog).getByLabelText('Reason (required)'), 'too risky')
    await userEvent.click(confirm)
    expect(decide).toHaveBeenCalledWith('a1', 'reject', 'too risky')
  })

  it('forgets a rejection reason when the founder goes back and approves instead', async () => {
    vi.spyOn(api, 'approvals').mockResolvedValue([approval])
    const decide = vi.spyOn(api, 'decideApproval').mockResolvedValue({ ...approval, status: 'approved' })
    wrap()
    await userEvent.click(await screen.findByRole('button', { name: /^Reject:/ }))
    await userEvent.type(await screen.findByLabelText('Reason (required)'), 'too risky')
    await userEvent.click(screen.getByRole('button', { name: 'Go back' }))
    await userEvent.click(screen.getByRole('button', { name: /^Approve:/ }))
    expect(await screen.findByLabelText('Reason (optional)')).toHaveValue('')
    await userEvent.click(screen.getByRole('button', { name: 'Approve plan' }))
    expect(decide).toHaveBeenCalledWith('a1', 'approve', '')
  })

  it('does not decide when the founder goes back, and keeps a failed decision on screen', async () => {
    vi.spyOn(api, 'approvals').mockResolvedValue([approval])
    const decide = vi.spyOn(api, 'decideApproval').mockRejectedValue(new Error('This has already been decided'))
    wrap()
    await userEvent.click(await screen.findByRole('button', { name: /^Approve:/ }))
    await userEvent.click(await screen.findByRole('button', { name: 'Go back' }))
    expect(decide).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: /^Approve:/ }))
    await userEvent.click(await screen.findByRole('button', { name: 'Approve plan' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('already been decided')
    expect(screen.getByRole('alertdialog')).toBeInTheDocument()
  })

  it('offers only rejection for a plan the Board never reviewed', async () => {
    const plan = { ...(approval.plan as NonNullable<Approval['plan']>), board_verdict: 'unavailable', board_rationale: null, board_alternative: null }
    vi.spyOn(api, 'approvals').mockResolvedValue([{ ...approval, kind: 'plan', plan }])
    wrap()
    const card = await screen.findByRole('article', { name: 'Decide: Ship it' })
    expect(card).toHaveTextContent('this plan cannot be approved')
    expect(within(card).queryByRole('button', { name: /^Approve:/ })).not.toBeInTheDocument()
    expect(within(card).getByRole('button', { name: /^Reject:/ })).toBeEnabled()
  })

  it('has empty states for both lists', async () => {
    vi.spyOn(api, 'approvals').mockResolvedValue([])
    wrap()
    expect(await screen.findByText('Nothing is waiting for your decision.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Decided' }))
    expect(await screen.findByText('No decisions yet.')).toBeInTheDocument()
  })
})

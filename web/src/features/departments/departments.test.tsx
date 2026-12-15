import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api, detailText, type Department } from '@/lib/api'
import { DepartmentsPage, emptyForm, scheduleText, slugFrom, toProposal } from './DepartmentsPage'

vi.mock('@tanstack/react-router', () => ({ Link: ({ children }: { children: React.ReactNode }) => <a href="#x">{children}</a> }))

const base: Department = {
  id: 'd1', slug: 'fixture-lab', name: 'Fixture Lab', purpose: 'Watches one fixture feed.',
  roles: [{ id: 'fixture-lab-lead', name: 'Lab Lead', reports_to: 'ceo', summary: 'Runs it' }],
  sources: ['https://example.org/feed.xml'], schedule: 'daily 07:00 UTC', briefing_key: 'fixture_lab',
  briefing_title: 'Fixture lab', budget_usd_month: 20, backlog_ref: null, status: 'proposed', active: false,
  policy: {}, build_slice: null, approval_id: 'a1', proposed_by: 'f@x.io', decided_by: null, decided_at: null,
  created_at: '2026-12-15T00:00:00Z',
}

const wrap = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <DepartmentsPage />
    </QueryClientProvider>,
  )
}
afterEach(() => vi.restoreAllMocks())

describe('proposal helpers', () => {
  it('builds the schedule text the server accepts', () => {
    expect(scheduleText({ frequency: 'manual', day: 'mon', time: '07:00' })).toBe('manual')
    expect(scheduleText({ frequency: 'daily', day: 'mon', time: '06:30' })).toBe('daily 06:30 UTC')
    expect(scheduleText({ frequency: 'weekly', day: 'fri', time: '18:00' })).toBe('weekly fri 18:00 UTC')
    expect(scheduleText({ frequency: 'monthly', day: 'mon', time: '09:15' })).toBe('monthly 09:15 UTC')
  })

  it('derives a short name and trims the proposal', () => {
    expect(slugFrom('  Consulting Intelligence! ')).toBe('consulting-intelligence')
    expect(slugFrom('a'.repeat(30) + ' b')).toBe('a'.repeat(30)) // cut at 31 must not end in a hyphen
    const p = toProposal({
      ...emptyForm(), slug: ' x-lab ', name: ' X Lab ', purpose: ' does things ', sources: 'https://a.org/x\n\n  https://b.org/y  ',
      roles: [{ name: ' Lead ', summary: ' runs it ' }], budget: '15', backlog_ref: ' ',
    })
    expect(p).toMatchObject({ slug: 'x-lab', name: 'X Lab', sources: ['https://a.org/x', 'https://b.org/y'], budget_usd_month: 15, backlog_ref: null })
    expect(p.roles).toEqual([{ name: 'Lead', summary: 'runs it' }])
  })

  it('turns a validation error list into one readable line', () => {
    expect(detailText([{ loc: ['body', 'sources', 0], msg: 'use https' }, { loc: ['body'], msg: 'bad' }])).toBe('sources 0: use https; bad')
    expect(detailText('plain')).toBe('plain')
    expect(detailText(undefined)).toBeUndefined()
  })
})

describe('DepartmentsPage', () => {
  it('shows a proposal as waiting and an approved one as registered but not active, with the build slice', async () => {
    vi.spyOn(api, 'departments').mockResolvedValue([
      { ...base, id: 'd2', slug: 'ok-lab', name: 'Approved Lab', status: 'approved', build_slice: '### <ID>: Approved Lab pipeline `[ ]`' },
      base,
    ])
    wrap()
    const approved = await screen.findByRole('article', { name: 'Approved Lab' })
    expect(approved).toHaveTextContent('Registered, not active yet')
    expect(approved).toHaveTextContent('cannot run')
    expect(within(approved).getByLabelText('Build slice')).toHaveTextContent('Approved Lab pipeline')
    const waiting = screen.getByRole('article', { name: 'Fixture Lab' })
    expect(waiting).toHaveTextContent('Waiting for your approval')
    expect(within(waiting).queryByLabelText('Build slice')).toBeNull()
  })

  it('has an empty state and a retry on error', async () => {
    vi.spyOn(api, 'departments').mockRejectedValueOnce(new ApiError(500, 'boom')).mockResolvedValue([])
    wrap()
    expect(await screen.findByRole('alert')).toHaveTextContent('boom')
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText(/No departments or projects yet/)).toBeInTheDocument()
  })

  it('sends the filled-in form for approval and says nothing is added until then', async () => {
    vi.spyOn(api, 'departments').mockResolvedValue([])
    const propose = vi.spyOn(api, 'proposeDepartment').mockResolvedValue(base)
    wrap()
    await userEvent.click(await screen.findByRole('button', { name: 'Add department or project' }))
    await userEvent.type(screen.getByLabelText('Name'), 'Fixture Lab')
    expect(screen.getByLabelText('Short name (id)')).toHaveValue('fixture-lab')
    await userEvent.type(screen.getByLabelText('What it is for'), 'Watches one fixture feed.')
    await userEvent.type(screen.getByLabelText('Lead role name'), 'Lab Lead')
    await userEvent.type(screen.getByLabelText('Lead role summary'), 'Runs the lab')
    await userEvent.type(screen.getByLabelText(/^Sources it may read/), 'https://example.org/feed.xml')
    await userEvent.selectOptions(screen.getByLabelText('Runs'), 'weekly')
    await userEvent.type(screen.getByLabelText('Briefing section title'), 'Fixture lab')
    await userEvent.clear(screen.getByLabelText(/^Budget/))
    await userEvent.type(screen.getByLabelText(/^Budget/), '20')
    await userEvent.click(screen.getByRole('button', { name: 'Send for approval' }))
    expect(propose).toHaveBeenCalledWith({
      slug: 'fixture-lab', name: 'Fixture Lab', purpose: 'Watches one fixture feed.',
      roles: [{ name: 'Lab Lead', summary: 'Runs the lab' }], sources: ['https://example.org/feed.xml'],
      schedule: 'weekly mon 07:00 UTC', briefing_title: 'Fixture lab', budget_usd_month: 20, backlog_ref: null,
    })
    expect(await screen.findByRole('status')).toHaveTextContent('Nothing is added to the org chart until you approve')
  })

  it('shows the server refusal and keeps the form', async () => {
    vi.spyOn(api, 'departments').mockResolvedValue([])
    vi.spyOn(api, 'proposeDepartment').mockRejectedValue(new ApiError(422, "the name 'fixture-lab' is already used by a department"))
    wrap()
    await userEvent.click(await screen.findByRole('button', { name: 'Add department or project' }))
    await userEvent.type(screen.getByLabelText('Name'), 'Fixture Lab')
    await userEvent.type(screen.getByLabelText('What it is for'), 'Watches one fixture feed.')
    await userEvent.type(screen.getByLabelText('Lead role name'), 'Lab Lead')
    await userEvent.type(screen.getByLabelText('Lead role summary'), 'Runs the lab')
    await userEvent.type(screen.getByLabelText('Briefing section title'), 'Fixture lab')
    await userEvent.click(screen.getByRole('button', { name: 'Send for approval' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('already used')
    expect(screen.getByLabelText('Name')).toHaveValue('Fixture Lab')
  })
})

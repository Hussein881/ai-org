import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api, type SystemHealth } from '@/lib/api'
import { HealthPage, size } from './HealthPage'

const now = new Date().toISOString()
const base: SystemHealth = {
  snapshot: {
    cli_auth: [],
    taken_at: now,
    stale: false,
    disk: { total_mb: 100_000, free_mb: 60_000 },
    memory: { total_mb: 16_000, available_mb: 9_000, swap_total_mb: 4_000, swap_free_mb: 4_000 },
    load: [0.5, 0.4, 0.3],
    cpus: 4,
    logs: [{ name: 'aiorg-worker.log', bytes: 2_000_000 }],
    listeners: [
      { address: '0.0.0.0', port: 22, scope: 'any' },
      { address: '100.66.205.39', port: 8000, scope: 'tailnet' },
    ],
    backups: { count: 2, newest: '20261215T033000Z', newest_bytes: 140_000, total_bytes: 280_000 },
  },
  worker_alive: true,
  heartbeat_at: now,
  last_backup: { kind: 'backup.completed', at: now, ok: true, detail: 'Set 20261215T033000Z, 136 KB, 904 rows' },
  last_restore_test: null,
  alerts: [],
}

const wrap = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <HealthPage />
    </QueryClientProvider>,
  )
}
afterEach(() => vi.restoreAllMocks())

describe('HealthPage', () => {
  it('shows backup status, ports by scope and resources', async () => {
    vi.spyOn(api, 'systemHealth').mockResolvedValue(base)
    wrap()
    const ports = await screen.findByRole('list', { name: 'Listening ports' })
    const items = ports.querySelectorAll('li')
    expect(items[0]).toHaveTextContent('All networks')
    expect(items[1]).toHaveTextContent('Tailscale only')
    expect(screen.getByText(/1 port\(s\) accept connections from outside Tailscale/)).toBeInTheDocument()
    expect(screen.getByText('Set 20261215T033000Z, 136 KB, 904 rows')).toBeInTheDocument()
    expect(screen.getByText('No restore test has run yet.')).toBeInTheDocument()
    expect(screen.getByText('Running')).toBeInTheDocument()
    expect(screen.getByLabelText('Disk 40% used')).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Health alerts' })).not.toBeInTheDocument()
  })

  it('lists open alerts and flags a stale snapshot and a failed backup', async () => {
    vi.spyOn(api, 'systemHealth').mockResolvedValue({
      ...base,
      snapshot: { ...base.snapshot!, stale: true },
      worker_alive: false,
      last_backup: { kind: 'backup.failed', at: now, ok: false, detail: 'pg_dump failed (exit 1)' },
      alerts: [{ id: 'a1', title: 'Nightly backup failed', body: 'pg_dump failed', created_at: now }],
    })
    wrap()
    const alerts = await screen.findByRole('list', { name: 'Health alerts' })
    expect(alerts).toHaveTextContent('Nightly backup failed')
    expect(screen.getByText('Failed')).toBeInTheDocument()
    expect(screen.getByText('Not running')).toBeInTheDocument()
    expect(screen.getByText(/out of date/)).toBeInTheDocument()
  })

  it('shows a sign-in card per CLI: days left, OK without a date, FAILED, unknown, not checked', async () => {
    const card = { checked_at: now, expires_at: null, days_left: null, reason: '' }
    const spy = vi.spyOn(api, 'systemHealth')
    spy.mockResolvedValue({
      ...base,
      snapshot: {
        ...base.snapshot!,
        cli_auth: [
          { ...card, cli: 'claude_cli', label: 'Claude', state: 'expiring', days_left: 2.5, expires_at: now },
          { ...card, cli: 'codex_cli', label: 'Codex', state: 'failed', reason: 'Codex CLI is signed out' },
        ],
      },
    })
    const view = wrap()
    const claude = await screen.findByLabelText('Claude CLI sign-in')
    expect(claude).toHaveTextContent('Ends soon')
    expect(claude).toHaveTextContent('2 days left')
    const codex = screen.getByLabelText('Codex CLI sign-in')
    expect(codex).toHaveTextContent('FAILED')
    expect(codex).toHaveTextContent('Run codex login on the server.')
    expect(codex).not.toHaveTextContent('days left')
    view.unmount()
    spy.mockResolvedValue({
      ...base,
      snapshot: {
        ...base.snapshot!,
        cli_auth: [
          { ...card, cli: 'claude_cli', label: 'Claude', state: 'ok' },
          { ...card, cli: 'codex_cli', label: 'Codex', state: 'something-new' },
        ],
      },
    })
    wrap()
    expect(await screen.findByLabelText('Claude CLI sign-in')).toHaveTextContent('Expiry date not reported by the CLI.')
    expect(screen.getByLabelText('Codex CLI sign-in')).toHaveTextContent('Unknown') // a state we don't know never crashes
  })

  it('says so when sign-in has not been checked yet', async () => {
    vi.spyOn(api, 'systemHealth').mockResolvedValue(base)
    wrap()
    expect(await screen.findByText('CLI sign-in has not been checked yet.')).toBeInTheDocument()
  })

  it('has an empty state before the first measurement', async () => {
    vi.spyOn(api, 'systemHealth').mockResolvedValue({
      ...base, snapshot: null, heartbeat_at: null, worker_alive: false, last_backup: null,
    })
    wrap()
    expect(await screen.findByText(/No measurements yet/)).toBeInTheDocument()
    expect(screen.getByText('No backup has run yet.')).toBeInTheDocument()
  })

  it('shows an error with a retry', async () => {
    vi.spyOn(api, 'systemHealth').mockRejectedValue(new ApiError(500, 'boom'))
    wrap()
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load system health: boom')
  })

  it('formats sizes', () => {
    expect(size(512)).toBe('0 KB')
    expect(size(140_000)).toBe('136 KB')
    expect(size(3 * 1024 * 1024)).toBe('3.0 MB')
  })
})

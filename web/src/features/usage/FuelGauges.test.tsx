import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, type ProviderGauge, type UsageOut } from '@/lib/api'
import { FuelGauges, describe as describeGauge, fuelSummary } from './FuelGauges'

const claude: ProviderGauge = {
  provider: 'claude_cli', label: 'Claude subscription', enabled: true, pricing_basis: 'subscription',
  status: 'ok', blocked_until: null,
  limits: [{ window: 'day', model: null, unit: 'calls', used: 12, limit: 80, hard: true, resets_at: '2026-11-26T00:00:00Z' }],
}
const apiGauge: ProviderGauge = {
  provider: 'anthropic_api', label: 'Claude API', enabled: true, pricing_basis: 'api', status: 'warn', blocked_until: null,
  limits: [{ window: 'month', model: null, unit: 'usd', used: 24.5, limit: 30, hard: true, resets_at: null }],
}
const wrap = (ui: React.ReactElement) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}
afterEach(() => vi.restoreAllMocks())

describe('FuelGauges', () => {
  it('shows a loading state, then one Fuel control naming the provider that runs low', async () => {
    vi.spyOn(api, 'usage').mockResolvedValue({ providers: [claude, apiGauge] } satisfies UsageOut)
    wrap(<FuelGauges />)
    expect(screen.getByRole('status')).toHaveTextContent('Loading fuel gauges…')
    expect(await screen.findByRole('button', { name: 'Fuel: Claude API running low' })).toBeInTheDocument()
  })

  it('shows an error with a retry that refetches', async () => {
    const spy = vi.spyOn(api, 'usage').mockRejectedValueOnce(new Error('down')).mockResolvedValue({ providers: [claude] })
    wrap(<FuelGauges />)
    const retry = await screen.findByRole('button', { name: /Fuel unavailable/ })
    await userEvent.click(retry)
    await waitFor(() => expect(spy).toHaveBeenCalledTimes(2))
    expect(await screen.findByRole('button', { name: 'Fuel: all providers OK' })).toBeInTheDocument()
  })

  it('opens the full gauges from the keyboard, with untruncated labels and numbers', async () => {
    vi.spyOn(api, 'usage').mockResolvedValue({ providers: [claude, apiGauge] })
    wrap(<FuelGauges />)
    const button = await screen.findByRole('button', { name: /^Fuel/ })
    button.focus()
    await userEvent.keyboard('{Enter}')
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('How much of each model allowance has been used')
    expect(screen.getByRole('region', { name: 'Claude subscription' })).toHaveTextContent('12 / 80')
    expect(screen.getByRole('region', { name: 'Claude API' })).toHaveTextContent('$24.50 / $30.00')
  })

  it('summarises by the worst enabled provider', () => {
    expect(fuelSummary([])).toEqual({ rank: 0, text: 'no providers enabled' })
    expect(fuelSummary([{ ...apiGauge, enabled: false }, claude]).rank).toBe(0)
    expect(fuelSummary([claude, { ...apiGauge, status: 'exhausted' }])).toEqual({ rank: 2, text: 'Claude API used up' })
  })

  it('describes empty, disabled and limitless providers without inventing numbers', () => {
    expect(describeGauge({ ...claude, limits: [{ ...claude.limits[0]!, used: 0, resets_at: null }] })).toMatch(/0 of 80 calls today, ok, no calls yet/)
    expect(describeGauge({ ...claude, enabled: false })).toBe('Claude subscription: disabled by policy')
    expect(describeGauge({ ...claude, limits: [] })).toBe('Claude subscription: no limit set')
  })
})

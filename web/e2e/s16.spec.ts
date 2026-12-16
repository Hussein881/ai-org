import { expect, test, type Page } from '@playwright/test'
import { axe, nav, seedHealth } from './helpers'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

const card = (cli: string, label: string, state: string, extra: object = {}) => ({
  cli,
  label,
  state,
  expires_at: null,
  days_left: null,
  reason: '',
  checked_at: new Date().toISOString(),
  ...extra,
})

for (const scheme of ['light', 'dark'] as const) {
  test(`S16: Health shows a CLI sign-in card per CLI with days left, OK and FAILED (${scheme})`, async ({ page }, info) => {
    const ends = new Date(Date.now() + 2.5 * 86_400_000).toISOString()
    seedHealth([
      card('claude_cli', 'Claude', 'expiring', { expires_at: ends, days_left: 2.5, reason: 'Claude sign-in ends soon' }),
      card('codex_cli', 'Codex', 'failed', { reason: 'Codex refused a call: sign-in failed' }),
    ])
    const problems: string[] = []
    page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
    page.on('pageerror', (e) => problems.push(e.message))
    await page.emulateMedia({ colorScheme: scheme })
    await login(page)
    await nav(page, info, 'System health')
    const group = page.getByRole('group', { name: 'CLI sign-in' })
    const claude = group.getByLabel('Claude CLI sign-in')
    await expect(claude).toContainText('Ends soon')
    await expect(claude).toContainText('2 days left')
    const codex = group.getByLabel('Codex CLI sign-in')
    await expect(codex).toContainText('FAILED')
    await expect(codex).toContainText('Run codex login on the server.')
    await axe(page)
    expect(problems).toEqual([])
  })
}

test('S16: an OK sign-in without a date says so, and an old snapshot shows the empty state', async ({ page }, info) => {
  seedHealth([card('claude_cli', 'Claude', 'ok'), card('codex_cli', 'Codex', 'unknown', { reason: 'Codex status output not recognised' })])
  await login(page)
  await nav(page, info, 'System health')
  await expect(page.getByLabel('Claude CLI sign-in')).toContainText('Expiry date not reported by the CLI.')
  await expect(page.getByLabel('Codex CLI sign-in')).toContainText('Unknown')
  seedHealth()
  await page.reload()
  await expect(page.getByText('CLI sign-in has not been checked yet.')).toBeVisible()
})

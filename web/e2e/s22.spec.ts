import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, nav } from './helpers'

const SHOTS = '../artifacts/screens/S22'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

test('S22: Usage shows prompt sizes and cache hit rate per role', async ({ page }, info) => {
  mkdirSync(SHOTS, { recursive: true })
  const problems: string[] = []
  page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
  page.on('pageerror', (e) => problems.push(e.message))
  // the numbers are stubbed: the ledger and the endpoint are covered by the integration tests
  await page.route('**/api/usage/context', (route) =>
    route.fulfill({
      json: {
        days: 7,
        calibration: 0.82,
        calibration_calls: 4,
        cache_hit_pct: 71.4,
        roles: [
          {
            role: 'coding-workers',
            calls: 12,
            avg_prompt_tokens: 1602,
            cache_hit_pct: 71.4,
            top: [
              { kind: 'constitution', tokens: 1269 },
              { kind: 'context_pack', tokens: 410 },
            ],
          },
        ],
      },
    }),
  )
  await login(page)
  await nav(page, info, 'Usage')

  const card = page.getByRole('region', { name: 'Context' })
  await expect(card).toContainText('Cache hit rate: 71%')
  const row = card.getByRole('row', { name: /coding-workers/ })
  await expect(row).toContainText('1,602')
  await expect(row).toContainText('Constitution 1,269 · Repository context 410')
  await expect(card).toContainText('calibrated against the real counts of 4 API calls')
  // keyboard: the wide table can be focused and scrolled
  await card.getByRole('group', { name: 'Prompt size by role' }).focus()
  await expect(card.getByRole('group', { name: 'Prompt size by role' })).toBeFocused()
  // phone: the page itself never scrolls sideways
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  await axe(page)
  await page.screenshot({ path: `${SHOTS}/usage-context-${info.project.name}.png`, fullPage: true })
  expect(problems).toEqual([])
})

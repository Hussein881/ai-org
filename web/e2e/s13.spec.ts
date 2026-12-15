import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, nav, seedHealth } from './helpers'

const SHOTS = '../artifacts/screens/S13'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

for (const scheme of ['light', 'dark'] as const) {
  test(`S13: System health shows the last backup, restore test, open ports and resources (${scheme})`, async ({ page }, info) => {
    seedHealth()
    mkdirSync(SHOTS, { recursive: true })
    const problems: string[] = []
    page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
    page.on('pageerror', (e) => problems.push(e.message))
    await page.emulateMedia({ colorScheme: scheme })
    await login(page)
    await nav(page, info, 'System health')
    await expect(page.getByRole('heading', { name: 'System health' })).toBeVisible()
    await expect(page.getByText('Set 20261215T033000Z, 136 KB, 904 rows')).toBeVisible()
    await expect(page.getByText('Set 20261215T033000Z: 24 tables, 904 rows match')).toBeVisible()
    const ports = page.getByRole('list', { name: 'Listening ports' })
    await expect(ports.getByRole('listitem')).toHaveCount(2)
    await expect(ports.getByRole('listitem').first()).toContainText('All networks')
    await expect(page.getByRole('progressbar', { name: /^Disk \d+% used$/ })).toBeVisible()
    await page.screenshot({ path: `${SHOTS}/health-${info.project.name}-${scheme}.png`, fullPage: true })
    await axe(page)
    // keyboard: the page region takes focus so it can be scrolled without a mouse
    await page.getByRole('region', { name: 'System health' }).focus()
    await expect(page.getByRole('region', { name: 'System health' })).toBeFocused()
    expect(problems).toEqual([])
  })
}

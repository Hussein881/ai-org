import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, nav } from './helpers'

const SHOTS = '../artifacts/screens/S14'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

for (const scheme of ['light', 'dark'] as const) {
  test(`S14: the Final report page shows the shipped report (${scheme})`, async ({ page }, info) => {
    mkdirSync(SHOTS, { recursive: true })
    const problems: string[] = []
    page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
    page.on('pageerror', (e) => problems.push(e.message))
    await page.emulateMedia({ colorScheme: scheme })
    await login(page)
    await nav(page, info, 'Final report')
    await expect(page.getByRole('heading', { name: 'Final report', level: 1 })).toBeVisible()
    const article = page.getByRole('article', { name: 'Report text' })
    await expect(article.getByRole('heading', { name: 'Executive result' })).toBeVisible()
    await expect(article).toContainText('Final verdict')
    await page.screenshot({ path: `${SHOTS}/report-${info.project.name}-${scheme}.png`, fullPage: true })
    await axe(page)
    // keyboard: the page region takes focus so a long report scrolls without a mouse
    await page.getByRole('region', { name: 'Final report' }).focus()
    await expect(page.getByRole('region', { name: 'Final report' })).toBeFocused()
    expect(problems).toEqual([])
  })
}

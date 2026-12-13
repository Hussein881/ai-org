import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'

const SHOTS = '../artifacts/screens/S05'
const serious = (v: { impact?: string | null }[]) => v.filter((x) => ['serious', 'critical'].includes(x.impact ?? ''))

test('briefing, alerts bell, settings and evidence', async ({ page }, info) => {
  mkdirSync(SHOTS, { recursive: true })
  const problems: string[] = []
  page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
  page.on('pageerror', (e) => problems.push(e.message))
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
  const phone = info.project.name === 'phone'

  // write a briefing on demand; it appears in the list and links its items to evidence
  await page.goto('/briefings')
  await page.getByRole('button', { name: 'Write one now' }).click()
  await page.getByRole('link', { name: /On demand/ }).first().click()
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
  await page.screenshot({ path: `${SHOTS}/briefing-${info.project.name}.png`, fullPage: true })
  expect(serious((await new AxeBuilder({ page }).analyze()).violations)).toEqual([])
  const evidence = page.getByRole('link', { name: 'evidence' }).first()
  if (await evidence.count()) {
    await evidence.click()
    await expect(page).toHaveURL(/\/(evidence|tasks)\//)
  }

  // the bell shows the briefing alert; a test alert is queued from Settings
  await page.goto('/settings')
  await expect(page.getByLabel('Constitution text')).toHaveValue(/## Who I am/)
  await expect(page.getByText(/from constitution\/founder\.md/).first()).toBeVisible()
  await page.getByRole('button', { name: 'Send a test alert' }).click()
  await expect(page.getByText(/Queued\./)).toBeVisible()
  await page.screenshot({ path: `${SHOTS}/settings-${info.project.name}.png`, fullPage: true })
  expect(serious((await new AxeBuilder({ page }).analyze()).violations)).toEqual([])
  const bell = page.getByRole('button', { name: /Alerts, \d+ unread/ })
  await expect(bell).not.toHaveAccessibleName('Alerts, 0 unread')
  await bell.click()
  await expect(page.getByRole('link', { name: 'Test alert from the AI Org' }).first()).toBeVisible()
  await page.screenshot({ path: `${SHOTS}/bell-${info.project.name}.png`, animations: 'disabled' })
  await page.keyboard.press('Escape')
  if (!phone) {
    await page.goto('/alerts')
    await expect(page.getByText(/Notion: /).first()).toBeVisible()
  }
  expect(problems).toEqual([])
})

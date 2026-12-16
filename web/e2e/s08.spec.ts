import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, emptyLedger, forgetEscalations, isPhone, nav, setAutonomy } from './helpers'

test.beforeEach(() => {
  emptyLedger()
  forgetEscalations()
  setAutonomy('approve_all') // this spec walks the Board + founder path (S17: not the default)
})

const SHOTS = '../artifacts/screens/S08'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

async function askCeo(page: Page, title: string) {
  await page.evaluate(async (t) => {
    const me = (await (await fetch('/api/auth/me')).json()) as { csrf_token: string }
    await fetch('/api/tasks', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token }, body: JSON.stringify({ title: t }) })
  }, title)
}

for (const scheme of ['light', 'dark'] as const) {
  test(`S08: CEO and Board disagree, the founder decides (${scheme})`, async ({ page }, info) => {
    mkdirSync(SHOTS, { recursive: true })
    const shot = (name: string) => page.screenshot({ path: `${SHOTS}/${name}-${info.project.name}-${scheme}.png` })
    const problems: string[] = []
    page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
    page.on('pageerror', (e) => problems.push(e.message))
    await page.emulateMedia({ colorScheme: scheme })
    await page.addInitScript((s) => localStorage.setItem('theme', s), scheme)
    await login(page)

    // the debate shows on the chart: messages light edges, the disagreement reaches the founder in red
    await page.goto('/org')
    await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
    if (!isPhone(info)) await expect(page.getByTestId('org-chart')).toBeVisible()
    const stamp = `${info.project.name} ${scheme} ${Date.now()}`
    const title = `Deploy ${stamp} [fake:disagree]`
    await askCeo(page, title)
    if (!isPhone(info)) {
      await expect(page.locator('.react-flow__edge.edge-message').first()).toBeAttached({ timeout: 20_000 })
      await expect(page.locator('.react-flow__edge.edge-escalation')).toBeAttached({ timeout: 20_000 })
      await shot('debate')
    }

    await nav(page, info, /^Approvals/) // the link's name also carries the pending count
    const card = page.getByRole('article', { name: `Decide: ${title}` })
    await expect(card).toBeVisible({ timeout: 20_000 })
    await expect(card).toContainText('Board Advisor strongly disagrees')
    await expect(card).toContainText('Try it in a test environment first.')
    await shot('decision')
    await axe(page)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)

    // keyboard: open the dialog, a rejection needs a reason
    await card.getByRole('button', { name: /^Reject:/ }).focus()
    await page.keyboard.press('Enter')
    const dialog = page.getByRole('alertdialog')
    await expect(dialog.getByRole('button', { name: 'Reject plan' })).toBeDisabled()
    await dialog.getByLabel('Reason (required)').fill('Not this week')
    await page.waitForTimeout(400)
    await shot('reject')
    await axe(page)
    await dialog.getByRole('button', { name: 'Reject plan' }).click()
    await expect(card).toBeHidden()

    // the denial persists
    await page.reload()
    await page.getByRole('button', { name: 'Decided' }).click()
    await expect(card).toContainText('Reason: Not this week')
    await expect(card.getByRole('button', { name: /^Approve:/ })).toHaveCount(0)
    await shot('decided')
    await axe(page)
    expect(problems).toEqual([])
  })
}

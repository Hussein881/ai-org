import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, emptyLedger, isPhone, nav } from './helpers'

test.beforeEach(() => emptyLedger())

const SHOTS = '../artifacts/screens/S10'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

/** POST through the page's own session, as the dashboard does. */
async function post<T>(page: Page, path: string, body?: unknown): Promise<T> {
  return page.evaluate(
    async ([p, b]) => {
      const me = (await (await fetch('/api/auth/me')).json()) as { csrf_token: string }
      const res = await fetch(p as string, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token },
        body: b ? JSON.stringify(b) : undefined,
      })
      return res.json()
    },
    [path, body] as const,
  ) as Promise<T>
}

for (const scheme of ['light', 'dark'] as const) {
  test(`S10: Correct this, the Policies page and the weekly review (${scheme})`, async ({ page }, info) => {
    mkdirSync(SHOTS, { recursive: true })
    const shot = (name: string) => page.screenshot({ path: `${SHOTS}/${name}-${info.project.name}-${scheme}.png` })
    const problems: string[] = []
    page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
    page.on('pageerror', (e) => problems.push(e.message))
    await page.emulateMedia({ colorScheme: scheme })
    await page.addInitScript((s) => localStorage.setItem('theme', s), scheme)
    await login(page)

    // a briefing item can be corrected
    const stamp = `${info.project.name} ${scheme} ${Date.now()}`
    await post(page, '/api/tasks', { title: `Corrected ${stamp}` })
    const b = await post<{ id: string }>(page, '/api/briefings')
    await page.goto(`/briefings/${b.id}`)
    const correct = page.getByRole('button', { name: /^Correct this: the briefing item/ }).first()
    await expect(correct).toBeVisible()
    await correct.focus()
    await page.keyboard.press('Enter')
    const dialog = page.getByRole('alertdialog')
    await expect(dialog.getByRole('button', { name: 'Send correction' })).toBeDisabled()
    await dialog.getByLabel('Your correction').fill(`leave this out ${stamp}`)
    await page.waitForTimeout(400)
    await shot('correct-dialog')
    await axe(page)
    await dialog.getByRole('button', { name: 'Send correction' }).click()
    await expect(dialog).toContainText('drafting a policy change')
    await dialog.getByRole('button', { name: 'Close' }).click()

    // it shows up under Policies with its outcome, next to the three policies
    await nav(page, info, 'Policies')
    await expect(page.getByRole('heading', { name: 'Policies', level: 1 })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Briefing', level: 2 })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'CEO change classification' })).toBeVisible()
    await expect(page.getByText(`leave this out ${stamp}`)).toBeVisible()
    await shot('policies')
    await axe(page)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)

    // the weekly review page: write one now, numbers and an honest "no proposals"
    await nav(page, info, 'Weekly review')
    await expect(page.getByRole('heading', { name: 'Weekly review', level: 1 })).toBeVisible()
    await page.getByRole('button', { name: 'Write one now' }).click()
    const review = page.getByRole('article').first()
    await expect(review).toContainText('Numbers', { timeout: 15_000 })
    await expect(review).toContainText('QA:')
    await expect(review).toContainText('None this week.')
    await shot('weekly-review')
    await axe(page)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)

    // Settings carries the schedule
    await nav(page, info, 'Settings')
    await expect(page.getByLabel('Weekly review on')).toHaveValue('6')
    await expect(page.getByLabel('Weekly review at')).toHaveValue('18:00')

    if (isPhone(info)) await expect(page.getByRole('button', { name: 'Open menu' })).toBeVisible()
    expect(problems).toEqual([])
  })
}

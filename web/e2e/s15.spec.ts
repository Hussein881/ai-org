import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, emptyLedger } from './helpers'

test.beforeEach(emptyLedger)

const SHOTS = '../artifacts/screens/S15'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

for (const scheme of ['light', 'dark'] as const) {
  test(`S15: a finished step shows its output on the task page (${scheme})`, async ({ page }, info) => {
    mkdirSync(SHOTS, { recursive: true })
    const problems: string[] = []
    page.on('console', (m) => ['error', 'warning'].includes(m.type()) && problems.push(m.text()))
    page.on('pageerror', (e) => problems.push(e.message))
    await page.emulateMedia({ colorScheme: scheme })
    await page.addInitScript((s) => localStorage.setItem('theme', s), scheme)
    await login(page)

    // a work task for a role other than the CEO; the e2e worker has no reply model, so it echoes
    const title = `S15 output ${scheme} ${info.project.name} ${Date.now()}`
    const id = await page.evaluate(async (t) => {
      const me = (await (await fetch('/api/auth/me')).json()) as { csrf_token: string }
      const r = await fetch('/api/tasks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token },
        body: JSON.stringify({ title: t, assignee: 'qa' }),
      })
      return ((await r.json()) as { id: string }).id
    }, title)

    await page.goto(`/tasks/${id}`)
    await expect(page.getByRole('heading', { name: title })).toBeVisible()
    const output = page.getByRole('region', { name: 'Output' })
    await expect(output).toBeVisible({ timeout: 20_000 }) // appears live when the run finishes
    await expect(output).toContainText(title)
    await expect(output).toContainText('did no work') // an echo is never passed off as work
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)
    await page.screenshot({ path: `${SHOTS}/task-output-${info.project.name}-${scheme}.png` })
    await axe(page)
    expect(problems).toEqual([])
  })
}

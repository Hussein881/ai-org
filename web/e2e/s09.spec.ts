import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, emptyLedger, isPhone } from './helpers'

test.beforeEach(() => emptyLedger())

const SHOTS = '../artifacts/screens/S09'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

/** The founder hands a feature straight to the Engineering Director (the API accepts any assignee). */
async function askEngineering(page: Page, title: string): Promise<string> {
  return page.evaluate(async (t) => {
    const me = (await (await fetch('/api/auth/me')).json()) as { csrf_token: string }
    const r = await fetch('/api/tasks', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token },
      body: JSON.stringify({ title: t, description: 'toy.slug.slugify(s): lower-case, spaces to dashes', assignee: 'engineering-director' }),
    })
    return ((await r.json()) as { id: string }).id
  }, title)
}

// The fake coding worker (AIORG_FAKE_CODING) commits a defective slugify first; its test fails, QA
// rejects it, and the repair round passes. Real sandbox (bubblewrap) and git, faked model calls.
test('S09: an engineering request goes Director -> coding worker -> QA, with diff and verdict', async ({ page }, info) => {
  test.setTimeout(120_000)
  mkdirSync(SHOTS, { recursive: true })
  const shot = (name: string) => page.screenshot({ path: `${SHOTS}/${name}-${info.project.name}.png`, fullPage: true })
  const problems: string[] = []
  page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
  page.on('pageerror', (e) => problems.push(e.message))
  await login(page)

  await page.goto('/org')
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
  const title = `Add slugify to toy ${info.project.name} ${Date.now()}`
  const id = await askEngineering(page, title)
  if (!isPhone(info)) {
    // the task card travels Director -> coding workers on the chart
    await expect(page.getByTestId('org-chart')).toBeVisible()
    await expect(page.locator('.react-flow__edge.edge-message[aria-label="Message from engineering-director to coding-workers"]')).toBeAttached({ timeout: 30_000 })
    await shot('chart')
  }

  // the engineering request completes once its card is dispatched; the code task links from it
  await page.goto(`/tasks/${id}`)
  const eng = page.getByRole('region', { name: 'Engineering' })
  const codeLink = eng.getByRole('link', { name: /^Coding task:/ })
  await expect(codeLink).toBeVisible({ timeout: 30_000 })
  await codeLink.click()

  // round 1: tests failed, QA failed with a defect; round 2: passed, diff shows the fix
  const section = page.getByRole('region', { name: 'Engineering' })
  await expect(section.getByTestId('qa-round-2')).toBeVisible({ timeout: 60_000 })
  await expect(page.getByText('completed', { exact: true }).first()).toBeVisible({ timeout: 30_000 })
  const r1 = section.getByTestId('qa-round-1')
  await expect(r1).toContainText('QA failed')
  await expect(r1).toContainText('tests failed')
  const r2 = section.getByTestId('qa-round-2')
  await expect(r2).toContainText('QA passed')
  await expect(r2).toContainText('tests passed')
  // S20: round 1 never reached QA (red tests); QA's first look is a full review
  await expect(section.getByTestId('qa-mode-1')).toHaveCount(0)
  await expect(section.getByTestId('qa-mode-2')).toHaveText('full review')
  await expect(section).toContainText(/task\/[0-9a-f]{8}/) // the branch; main is untouched
  const diff = r2.getByLabel('Diff for round 2')
  await expect(diff).toContainText('.lower()')
  await diff.focus() // the diff scrolls with the keyboard
  await expect(diff).toBeFocused()
  await shot('verdict')
  await axe(page)
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)
  expect(problems).toEqual([])
})

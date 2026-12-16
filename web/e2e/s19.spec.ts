import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, emptyLedger, isPhone, nav, resetSettings, setAutonomy } from './helpers'

const SHOTS = '../artifacts/screens/S19'

// The Usage card reads the plans the first test made, so the two run in order.
test.describe.configure({ mode: 'serial' })
test.beforeAll(() => {
  emptyLedger()
  resetSettings()
  setAutonomy('headless')
})
// the e2e database outlives the run: leave it as the other specs expect
test.afterAll(() => setAutonomy('approve_all'))

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

function watch(page: Page): string[] {
  const problems: string[] = []
  page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
  page.on('pageerror', (e) => problems.push(e.message))
  return problems
}

test('S19: a plan shows the CEO and Chief of Staff exchange, and each point can be rated', async ({ page }, info) => {
  mkdirSync(SHOTS, { recursive: true })
  const problems = watch(page)
  await login(page)
  const title = `Tidy the README ${info.project.name} ${Date.now()}`
  const id = await page.evaluate(async (t) => {
    const me = (await (await fetch('/api/auth/me')).json()) as { csrf_token: string }
    const res = await fetch('/api/tasks', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token },
      body: JSON.stringify({ title: t }),
    })
    return ((await res.json()) as { id: string }).id
  }, title)
  await page.goto(`/tasks/${id}`)
  // the fake CEO drafts, the fake Chief of Staff raises one point, the CEO accepts it and stamps
  const tab = page.getByRole('tab', { name: 'Deliberation' })
  await expect(tab).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true')

  // keyboard: from Overview, the arrow key moves to Deliberation
  await page.getByRole('tab', { name: 'Overview' }).focus()
  await page.keyboard.press('ArrowRight')
  await expect(tab).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(tab).toHaveAttribute('aria-selected', 'true')

  await expect(page.getByTestId('deliberation-status')).toContainText(/^Reviewed by the Chief of Staff .*1 round\. The plan changed\./)
  const changes = page.getByRole('region', { name: 'Plan changes' })
  await expect(changes.getByText('Carry it out and check the result')).toBeVisible()
  await expect(changes.getByText(/changed: title/)).toBeVisible()
  await expect(changes.getByText('Scope the request', { exact: true })).toBeVisible()
  await expect(changes.getByText('Scope the request, then carry it out and check it.')).toBeVisible() // summary: draft → final

  const point = page.getByRole('listitem', { name: 'Point 1' })
  await expect(point.getByText('minor', { exact: true })).toBeVisible()
  await expect(point.getByText('accepted', { exact: true })).toBeVisible()
  await expect(point.getByText('Step b does not say how we know it is done.')).toBeVisible()
  await expect(point.getByText('CEO: Agreed: b now checks the result.')).toBeVisible()

  const calls = page.getByRole('region', { name: 'Model calls' })
  await expect(calls.getByRole('cell', { name: 'CEO draft' })).toBeVisible()
  await expect(calls.getByRole('cell', { name: 'Chief of Staff critique' })).toBeVisible()
  await expect(calls.getByRole('cell', { name: 'CEO final' })).toBeVisible()
  await expect(calls.getByRole('row')).toHaveCount(4) // header + draft, critique, final: 2 extra calls

  // 👍 is saved and kept after a reload; pressing it again clears it
  const up = point.getByRole('button', { name: 'Point 1: helpful' })
  await expect(up).toHaveAttribute('aria-pressed', 'false')
  await up.click()
  await expect(up).toHaveAttribute('aria-pressed', 'true')
  await page.screenshot({ path: `${SHOTS}/deliberation-${info.project.name}.png`, fullPage: true })
  await axe(page)
  await page.reload()
  await page.getByRole('tab', { name: 'Deliberation' }).click()
  await expect(page.getByRole('button', { name: 'Point 1: helpful' })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: 'Point 1: not helpful' }).click()
  await expect(page.getByRole('button', { name: 'Point 1: not helpful' })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('button', { name: 'Point 1: helpful' })).toHaveAttribute('aria-pressed', 'false')
  await page.getByRole('button', { name: 'Point 1: not helpful' }).click()
  await expect(page.getByRole('button', { name: 'Point 1: not helpful' })).toHaveAttribute('aria-pressed', 'false')
  if (isPhone(info)) await expect(page.getByRole('button', { name: 'Point 1: helpful' })).toBeInViewport()
  expect(problems).toEqual([])
})

test('S19: Usage shows whether the Chief of Staff is worth it', async ({ page }, info) => {
  const problems = watch(page)
  await login(page)
  await nav(page, info, 'Usage')
  await expect(page.getByRole('heading', { name: 'Usage', exact: true })).toBeVisible()
  const card = page.getByLabel('Chief of Staff effectiveness')
  await expect(card.getByText('Chief of Staff review: is it worth it?')).toBeVisible()
  await expect(card.getByText(/\d+ of \d+ plans reviewed by the Chief of Staff/)).toBeVisible()
  await expect(card.getByText('Points accepted', { exact: true })).toBeVisible()
  await expect(card.getByText('Codex calls', { exact: true })).toBeVisible()
  await expect(card.getByRole('row', { name: /Changed by the CoS/ })).toBeVisible()
  await expect(card.getByText(/No recommendation: the weekly review suggests narrowing/)).toBeVisible()
  await expect(page.getByRole('region', { name: 'Model quota' })).toBeVisible()
  await page.screenshot({ path: `${SHOTS}/usage-${info.project.name}.png`, fullPage: true })
  await axe(page)
  expect(problems).toEqual([])
})

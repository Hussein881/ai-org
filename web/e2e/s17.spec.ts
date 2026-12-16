import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, emptyLedger, isPhone, nav, resetSettings, setAutonomy } from './helpers'

const SHOTS = '../artifacts/screens/S17'

test.beforeEach(() => {
  emptyLedger()
  resetSettings()
  setAutonomy('approve_all')
})
// the e2e database outlives the run: leave it as the other specs expect
test.afterAll(() => {
  resetSettings()
  setAutonomy('approve_all')
})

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

for (const scheme of ['light', 'dark'] as const) {
  test(`S17: Settings > Autonomy, Budgets and Prompts (${scheme})`, async ({ page }, info) => {
    mkdirSync(SHOTS, { recursive: true })
    const shot = (name: string) => page.screenshot({ path: `${SHOTS}/${name}-${info.project.name}-${scheme}.png`, fullPage: true })
    const problems = watch(page)
    await page.emulateMedia({ colorScheme: scheme })
    await page.addInitScript((s) => localStorage.setItem('theme', s), scheme)
    await login(page)
    await nav(page, info, 'Settings')

    // General is the first tab and still holds delivery and the constitution
    await expect(page.getByRole('tab', { name: 'General' })).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByLabel('Constitution text')).toBeVisible()

    // Autonomy: keyboard reaches the tabs; the level and the hard floor show; a change saves
    await page.getByRole('tab', { name: 'General' }).focus()
    await page.keyboard.press('ArrowRight') // moves focus; Enter opens the tab (manual activation)
    await expect(page.getByRole('tab', { name: 'Autonomy' })).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('tab', { name: 'Autonomy' })).toHaveAttribute('aria-selected', 'true')
    await expect(page).toHaveURL(/#autonomy$/)
    await expect(page.getByRole('radio', { name: /Approve all/ })).toBeChecked()
    await expect(page.getByText('Reading secrets')).toBeVisible()
    const save = page.getByRole('button', { name: 'Save', exact: true })
    await expect(save).toBeDisabled()
    await page.getByRole('radio', { name: /Headless/ }).check()
    await save.click()
    await expect(page.getByRole('status').filter({ hasText: 'Saved.' })).toBeVisible()
    await page.reload()
    await expect(page.getByRole('radio', { name: /Headless/ })).toBeChecked() // the hash kept the tab
    await axe(page)
    await shot('autonomy')

    // Budgets: an out-of-range value cannot be saved; a valid change and a route override can
    await page.getByRole('tab', { name: 'Budgets' }).click()
    const parallel = page.getByLabel('Parallel agents')
    await expect(parallel).toHaveValue('2')
    await parallel.fill('9')
    await expect(page.getByRole('button', { name: 'Save budgets' })).toBeDisabled()
    await expect(page.getByText('A value is out of range.')).toBeVisible()
    await parallel.fill('3')
    await page.getByLabel('qa', { exact: true }).selectOption('claude_cli:opus')
    await page.getByRole('button', { name: 'Save budgets' }).click()
    await expect(page.getByRole('status').filter({ hasText: 'Saved.' })).toBeVisible()
    await page.reload()
    await expect(page.getByLabel('Parallel agents')).toHaveValue('3')
    await expect(page.getByLabel('qa', { exact: true })).toHaveValue('claude_cli:opus')
    await axe(page)
    await shot('budgets')

    // Prompts: edit -> v2, history with a diff against the current text, reset to default -> v3
    await page.getByRole('tab', { name: 'Prompts' }).click()
    await page.getByLabel('Prompt', { exact: true }).selectOption('qa')
    const box = page.getByLabel('Prompt text')
    await expect(box).toHaveValue(/Review this change independently/)
    await box.fill('Review this change independently and briefly. Reply with only a JSON object.')
    await page.getByRole('button', { name: 'Save new version' }).click()
    const picker = page.getByLabel('Prompt', { exact: true })
    await expect(picker).toContainText('QA reviewer (v2)')
    await page.getByRole('button', { name: 'View and diff' }).last().click() // v1, the default
    await expect(page.getByLabel('Diff against the current version')).toContainText('+Review this change independently and briefly.')
    await axe(page)
    await shot('prompts')
    await page.getByRole('button', { name: 'Reset to default' }).click()
    await expect(picker).toContainText('QA reviewer (v3, default)')
    await expect(box).toHaveValue(/Review this change independently\. You are QA/)
    await expect(page.getByRole('button', { name: 'Reset to default' })).toBeDisabled()
    await expect(page.getByText(/reset to default by/)).toBeVisible()
    if (isPhone(info)) await expect(page.getByRole('tab', { name: 'Prompts' })).toBeInViewport()
    expect(problems).toEqual([])
  })
}

test('S17: a headless plan runs with no approval and the task shows "auto-approved (headless)"', async ({ page }, info) => {
  const problems = watch(page)
  setAutonomy('headless')
  await login(page)
  const title = `Improve the docs ${info.project.name} ${Date.now()}`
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
  await expect(async () => {
    await page.reload()
    await expect(page.getByText('auto-approved (headless)')).toBeVisible({ timeout: 2_000 })
  }).toPass({ timeout: 30_000 })
  const pending = await page.evaluate(async () => (await (await fetch('/api/approvals?state=pending')).json()) as { title: string }[])
  expect(pending.filter((a) => a.title.includes(title))).toEqual([])
  await axe(page)
  expect(problems).toEqual([])
})

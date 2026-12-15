import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, emptyLedger, isPhone, nav } from './helpers'

test.beforeEach(emptyLedger)

const SHOTS = '../artifacts/screens/S05b/after'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

for (const scheme of ['light', 'dark'] as const) {
  test(`S05b: Today, Org, Tasks, Briefings, Settings (${scheme})`, async ({ page }, info) => {
    mkdirSync(SHOTS, { recursive: true })
    const problems: string[] = []
    page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
    page.on('pageerror', (e) => problems.push(e.message))
    await page.emulateMedia({ colorScheme: scheme })
    await page.addInitScript((s) => localStorage.setItem('theme', s), scheme)
    const shot = async (name: string) => {
      await page.waitForTimeout(400)
      await page.screenshot({ path: `${SHOTS}/${name}-${info.project.name}-${scheme}.png`, fullPage: true })
    }
    const noSideways = async () =>
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)

    // Today is the landing page and says what needs the founder
    await login(page)
    await expect(page).toHaveURL(/\/$/)
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(/needs? you/)
    for (const s of ['Decisions needed', 'Running now', 'Recent activity', 'Latest briefing', 'Fuel'])
      await expect(page.getByRole('heading', { name: s, exact: true })).toBeVisible()
    await shot('today')
    await axe(page)
    await noSideways()

    // header holds only status, stop, fuel, bell and the user menu; navigation sits in the sidebar or menu
    await expect(page.getByRole('banner').getByRole('link')).toHaveCount(0)
    if (isPhone(info)) await expect(page.getByRole('navigation', { name: 'Main' })).toBeHidden()

    // Org chart: cards show activity, the model chip only in the drawer
    await nav(page, info, 'Org chart')
    await expect(page).toHaveURL(/\/org$/)
    await expect(page.getByRole('heading', { name: 'Org chart', level: 1 })).toBeVisible()
    await expect(page.getByText('codex_cli / default')).toHaveCount(0)
    await shot('org')
    await axe(page)
    await noSideways()

    // Tasks: search narrows the board and can be cleared
    await nav(page, info, 'Tasks')
    await expect(page.getByRole('heading', { name: 'Tasks', level: 1 })).toBeVisible()
    const title = `S05b ${scheme} ${info.project.name} ${Date.now()}`
    const own = new RegExp(`^${title}`) // not the plan's "Board review: <title>" task
    await page.getByLabel('Task', { exact: true }).fill(title)
    await page.getByRole('button', { name: 'Assign to CEO' }).click()
    await expect(page.getByRole('link', { name: own })).toBeVisible()
    await expect(page.getByRole('region', { name: 'Done' }).getByRole('link', { name: own })).toBeVisible({ timeout: 20_000 })
    const search = page.getByRole('searchbox', { name: 'Search tasks by title' })
    await search.fill('no task is called this zzz')
    await expect(page.getByText('No tasks match these filters.')).toBeVisible()
    await search.fill(title)
    await expect(page.getByRole('link', { name: own })).toBeVisible()
    await page.getByRole('button', { name: 'Clear filters' }).click()
    await expect(search).toHaveValue('')
    const showAll = page.getByRole('button', { name: /^Show all \d+/ })
    if (await showAll.count()) {
      await showAll.click()
      await expect(page.getByRole('button', { name: 'Show the latest 20' })).toBeVisible()
    }
    await shot('tasks')
    await axe(page)
    await noSideways()

    // Briefings
    await nav(page, info, 'Briefings')
    await expect(page.getByRole('heading', { name: 'Status briefings', level: 1 })).toBeVisible()
    await shot('briefings')
    await axe(page)
    await noSideways()

    // Settings: the constitution preview renders Markdown beside the editor
    await nav(page, info, 'Settings')
    await expect(page.getByLabel('Constitution text')).toHaveValue(/## Who I am/)
    await expect(page.getByRole('region', { name: 'Preview' }).getByRole('heading', { name: 'Who I am' })).toBeVisible()
    await shot('settings')
    await axe(page)
    await noSideways()

    // user menu: theme and sign out
    await page.getByRole('button', { name: 'Account and theme' }).click()
    await expect(page.getByRole('menuitemcheckbox', { name: 'Dark mode' })).toBeVisible()
    await page.keyboard.press('Escape')
    expect(problems).toEqual([])
  })
}

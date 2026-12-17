import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, emptyLedger, forgetDepartments, isPhone, nav } from './helpers'

test.beforeEach(() => {
  emptyLedger()
  forgetDepartments()
})
test.afterAll(() => forgetDepartments())

const SHOTS = '../artifacts/screens/S12'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

/** POST through the page's own session, as the dashboard does. */
async function post<T>(page: Page, path: string): Promise<T> {
  return page.evaluate(async (p) => {
    const me = (await (await fetch('/api/auth/me')).json()) as { csrf_token: string }
    const res = await fetch(p, { method: 'POST', headers: { 'X-CSRF-Token': me.csrf_token } })
    return res.json()
  }, path) as Promise<T>
}

for (const scheme of ['light', 'dark'] as const) {
  test(`S12: register a fixture department, approve it, see its card; the skills registry (${scheme})`, async ({ page }, info) => {
    mkdirSync(SHOTS, { recursive: true })
    const shot = (name: string) => page.screenshot({ path: `${SHOTS}/${name}-${info.project.name}-${scheme}.png` })
    const problems: string[] = []
    // the 422 is the refusal this spec provokes on purpose (work for an inactive department)
    page.on(
      'console',
      (m) =>
        ['error', 'warning'].includes(m.type()) &&
        !m.text().includes('401 (Unauthorized)') &&
        !m.text().includes('422 (Unprocessable Entity)') &&
        problems.push(m.text()),
    )
    page.on('pageerror', (e) => problems.push(e.message))
    await page.emulateMedia({ colorScheme: scheme })
    await page.addInitScript((s) => localStorage.setItem('theme', s), scheme)
    await login(page)
    // desktop draws the org chart as buttons, the phone lists them
    const roleCard = (name: string) =>
      isPhone(info)
        ? page.getByRole('list', { name: 'Roles' }).getByRole('button', { name: new RegExp(`^${name}`) })
        : page.getByRole('button', { name: new RegExp(`^${name}`) })
    const noOverflow = async () =>
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)

    // the form
    await nav(page, info, 'Departments')
    await expect(page.getByRole('heading', { name: 'Departments and projects', level: 1 })).toBeVisible()
    await expect(page.getByText('No departments or projects yet')).toBeVisible()
    await page.getByRole('button', { name: 'Add department or project' }).click()
    await page.getByLabel('Name', { exact: true }).fill('Fixture Lab')
    await expect(page.getByLabel('Short name (id)')).toHaveValue('fixture-lab')
    await page.getByLabel('What it is for').fill('A fixture department that watches one test feed.')
    await page.getByLabel('Lead role name').fill('Lab Lead')
    await page.getByLabel('Lead role summary').fill('Runs the fixture lab.')
    await page.getByLabel(/^Sources it may read/).fill('https://example.org/feed.xml')
    await page.getByLabel('Runs', { exact: true }).selectOption('daily')
    await page.getByLabel('Briefing section title').fill('Fixture lab')
    await page.getByLabel(/^Budget/).fill('20')
    await shot('form')
    await axe(page)
    await noOverflow()
    await page.getByRole('button', { name: 'Send for approval' }).click()
    await expect(page.getByRole('status').filter({ hasText: 'Nothing is added to the org chart' })).toBeVisible()
    await page.getByRole('button', { name: 'Done' }).click()
    await expect(page.getByRole('article', { name: 'Fixture Lab' })).toContainText('Waiting for your approval')

    // not on the org chart before approval
    await nav(page, info, 'Org chart')
    await expect(roleCard('CEO')).toBeVisible()
    await expect(roleCard('Lab Lead')).toHaveCount(0)

    // approve it
    await nav(page, info, /^Approvals/) // the link's name also carries the pending count
    const card = page.getByRole('article', { name: 'Add department: Fixture Lab' })
    await expect(card).toContainText('New department or project')
    await expect(card).toContainText('Lab Lead')
    await shot('approval')
    await axe(page)
    await card.getByRole('button', { name: /^Approve:/ }).click()
    const dialog = page.getByRole('alertdialog')
    await expect(dialog).toContainText('stays inactive')
    await dialog.getByRole('button', { name: 'Approve proposal' }).click()
    await expect(card).toHaveCount(0)

    // registered, not active, with a build slice to paste
    await nav(page, info, 'Departments')
    const dept = page.getByRole('article', { name: 'Fixture Lab' })
    await expect(dept).toContainText('Registered, not active yet')
    await expect(dept.getByLabel('Build slice')).toContainText('Fixture Lab pipeline')
    await expect(dept.getByLabel('Build slice')).toContainText('ceo→fixture-lab-lab-lead (work)')
    await shot('registered')
    await axe(page)
    await noOverflow()

    // its card is on the org chart, marked not active
    await nav(page, info, 'Org chart')
    await expect(roleCard('Lab Lead')).toBeVisible({ timeout: 15_000 })
    await expect(roleCard('Lab Lead')).toContainText('Not active')
    await shot('org')
    await axe(page)

    // it cannot take work
    const refused = await page.evaluate(async () => {
      const me = (await (await fetch('/api/auth/me')).json()) as { csrf_token: string }
      const res = await fetch('/api/tasks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token },
        body: JSON.stringify({ title: 'try it', assignee: 'fixture-lab-lab-lead' }),
      })
      return res.status
    })
    expect(refused).toBe(422)

    // its briefing section is there, empty
    const b = await post<{ id: string }>(page, '/api/briefings')
    await page.goto(`/briefings/${b.id}`)
    const section = page.getByRole('region', { name: 'Fixture lab' })
    await expect(section).toContainText('Nothing yet.')
    await shot('briefing')
    await axe(page)

    // the skills registry
    await nav(page, info, 'Skills')
    await expect(page.getByRole('heading', { name: 'Skills', level: 1 })).toBeVisible()
    const list = page.getByRole('list', { name: 'Skills' })
    await expect(list.getByRole('listitem').filter({ hasText: 'react-best-practices' })).toContainText('approved')
    await shot('skills')
    await axe(page)
    await noOverflow()

    if (isPhone(info)) await expect(page.getByRole('button', { name: 'Open menu' })).toBeVisible()
    expect(problems).toEqual([])
  })
}

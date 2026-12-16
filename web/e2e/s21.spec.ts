import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, emptyLedger, isPhone, nav, setAutonomy, sql } from './helpers'

const SHOTS = '../artifacts/screens/S21'
const AI_ORG = '00000000-0000-4000-8000-0000000a1046'
const CODE = '00000000-0000-4000-8000-000000002101'
const RUN = '00000000-0000-4000-8000-000000002111'
const REPO = 's21-site'
const PR = 'https://github.com/acme/s21-site/pull/7'

// Only a finished deploy is seeded (never `requested`), so no worker ever tries to deploy from it.
const forget = () =>
  sql(
    `delete from runs where task_id = '${CODE}'; delete from tasks where id = '${CODE}';` +
      `delete from app_settings where key = 'deploy';` +
      `update tasks set repo_id = null where repo_id in (select id from repos where name = '${REPO}');` +
      `delete from repos where name = '${REPO}';` +
      `update repos set deploy_hook = true, enabled = true where id = '${AI_ORG}';`,
  )

test.beforeEach(() => {
  forget()
  emptyLedger()
  setAutonomy('approve_all') // a CEO request waits for the Board and the founder: no step runs
})
test.afterEach(() => {
  forget()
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

test('S21: repositories, repo picker, PR link, auto-deploy switch and the last deploy on Health', async ({ page }, info) => {
  mkdirSync(SHOTS, { recursive: true })
  const shot = (name: string) => page.screenshot({ path: `${SHOTS}/${name}-${info.project.name}.png`, fullPage: true })
  const problems = watch(page)
  const last = {
    state: 'rolled_back',
    last: {
      state: 'rolled_back',
      note: 'health check failed after deploy; rolled back to the backup',
      commit: 'abcdef1234567890abcdef1234567890abcdef12',
      finished_at: new Date().toISOString(),
    },
  }
  sql(
    `insert into app_settings (key, value, actor, updated_at) values ('deploy', '${JSON.stringify(last)}', 'operations', now());` +
      `insert into tasks (id, created_at, updated_at, schema_version, data_class, title, description, status, assignee, actor, kind, repo_id) ` +
      `values ('${CODE}', now(), now(), 1, 'founder_private', 'S21 e2e coding task', '', 'completed', 'coding-workers', 'e2e', 'code', '${AI_ORG}');` +
      `insert into runs (id, created_at, schema_version, data_class, task_id, attempt, status, started_at, finished_at, result) ` +
      `values ('${RUN}', now(), 1, 'founder_private', '${CODE}', 1, 'succeeded', now(), now(), '${JSON.stringify({ result: 'pr', pr_url: PR, pushed_commit: 'b'.repeat(40) })}');`,
  )
  await login(page)

  // Settings > Repositories: ai-org is seeded; the founder adds an outside repository
  await nav(page, info, 'Settings')
  await page.getByRole('tab', { name: 'Repositories' }).click()
  const list = page.getByRole('list', { name: 'Repositories' })
  await expect(list.getByText('ai-org', { exact: true })).toBeVisible()
  await expect(list.getByText('deploys itself')).toBeVisible()
  await page.getByRole('button', { name: 'Add repository' }).click()
  const form = page.getByRole('form', { name: 'Add a repository' })
  await form.getByLabel(/^Name/).fill(REPO)
  await form.getByLabel(/^Remote URL/).fill('git@github.com:acme/s21-site.git')
  await form.getByLabel(/^Test command/).fill('npm test')
  await shot('repo-form')
  await axe(page)
  await form.getByRole('button', { name: 'Add repository' }).click()
  await expect(list.getByText(REPO, { exact: true })).toBeVisible()
  await expect(list.getByText('pull request').first()).toBeVisible()
  // a refusal is shown, not swallowed
  await page.getByRole('button', { name: 'Add repository' }).click()
  await form.getByLabel(/^Name/).fill('bad')
  await form.getByLabel(/^Remote URL/).fill('/srv/aiorg/secrets')
  await form.getByLabel(/^Test command/).fill('true')
  await form.getByRole('button', { name: 'Add repository' }).click()
  await expect(form.getByText(/Not saved: a new remote must be/)).toBeVisible()
  await form.getByRole('button', { name: 'Cancel' }).click()

  // Settings > Autonomy: the auto-deploy switch is saved
  await page.getByRole('tab', { name: 'Autonomy' }).click()
  const auto = page.getByRole('checkbox', { name: /Deploy ai-org by itself/ })
  await expect(auto).toBeChecked()
  // the seeded rollback holds new deploys until this page is saved
  await expect(page.getByText(/new deploys wait/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Save' })).toBeEnabled()
  await auto.click()
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Saved.' })).toBeVisible()
  const saved = await (await page.request.get('/api/settings/autonomy')).json()
  expect(saved.auto_deploy).toBe(false)
  await expect(page.getByText(/new deploys wait/)).toBeHidden() // the save released the hold

  // Tasks > New: pick a repository; the request carries it. The POST is answered here, not by the
  // API: a real CEO request on ai-org would leave a plan in the shared e2e database that a later
  // spec could approve. The API side (repo_id stored, refused when unknown) is in pytest.
  let sent: Record<string, unknown> | null = null
  await page.route('**/api/tasks', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    sent = route.request().postDataJSON() as Record<string, unknown>
    const now = new Date().toISOString()
    await route.fulfill({
      status: 201,
      json: { id: CODE, title: sent.title, description: '', status: 'ready', assignee: 'ceo', created_at: now, updated_at: now, repo_id: AI_ORG },
    })
  })
  await nav(page, info, 'Tasks')
  await page.getByLabel('Repository').selectOption({ label: 'ai-org' })
  await page.getByLabel('Task', { exact: true }).fill('S21 e2e request')
  await shot('task-new')
  await axe(page)
  await page.getByRole('button', { name: 'Assign to CEO' }).click()
  await expect.poll(() => sent).toMatchObject({ title: 'S21 e2e request', assignee: 'ceo', repo_id: AI_ORG })
  await expect(page.getByLabel('Task', { exact: true })).toHaveValue('')
  await page.unroute('**/api/tasks')

  // the coding task's page shows the repository and the PR link
  await page.goto(`/tasks/${CODE}`)
  const eng = page.getByRole('region', { name: 'Engineering' })
  await expect(eng.getByText('ai-org')).toBeVisible()
  await expect(eng.getByRole('link', { name: 'Pull request' })).toHaveAttribute('href', PR)
  await shot('task-result')
  await axe(page)

  // Health: the last deploy
  await nav(page, info, 'System health')
  const card = page.getByLabel('Last deploy')
  await expect(card.getByText('Rolled back').first()).toBeVisible()
  await expect(card.getByText('abcdef1234')).toBeVisible()
  await expect(card.getByText(/health check failed after deploy/)).toBeVisible()
  await shot('health-deploy')
  await axe(page)
  if (isPhone(info)) {
    const width = await page.evaluate(() => document.documentElement.scrollWidth)
    expect(width).toBeLessThanOrEqual(page.viewportSize()!.width + 1)
  }
  // the one refused save above is meant to answer 422; anything else is a problem
  const refused = 'Failed to load resource: the server responded with a status of 422 (Unprocessable Entity)'
  expect(problems.filter((p) => p === refused)).toHaveLength(1)
  expect(problems.filter((p) => p !== refused)).toEqual([])
})

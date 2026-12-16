import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, sql } from './helpers'

const SHOTS = '../artifacts/screens/S20'
const ID = (n: number) => `00000000-0000-4000-8000-00000000${String(n).padStart(4, '0')}`
const [CODE, RUN1, RUN2, QA1, QA2] = [ID(2001), ID(2011), ID(2012), ID(2021), ID(2022)]

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

const forget = () =>
  sql(
    `delete from qa_reviews where task_id = '${CODE}'; delete from runs where task_id = '${CODE}'; delete from tasks where id = '${CODE}';`,
  )

test.beforeEach(forget)
test.afterEach(forget)

// A code task QA stopped (failed_qa, so the worker never claims it): round 1 a full review, round 2
// a verify round that checked the listed defect and filed one outside the change in the backlog.
test('S20: QA rounds show full review vs verify and the defects a verify round checked', async ({ page }, info) => {
  mkdirSync(SHOTS, { recursive: true })
  const problems: string[] = []
  page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
  page.on('pageerror', (e) => problems.push(e.message))
  const d1 = { file: 'toy/slug.py', line: 2, issue: 'no unicode handling', fp: 'aaaaaaaaaaaa' }
  const outside = { file: 'tests/test_slug.py', line: 3, issue: 'imports are not sorted', fp: 'bbbbbbbbbbbb', backlog: true }
  const checked = [{ id: 'D1', issue: 'toy/slug.py:2 no unicode handling', fixed: false, note: 'still ASCII only' }]
  const review = (id: string, run: string, round: number, mode: string, defects: object[], chk: object[]) =>
    `('${id}', now(), 1, 'founder_private', '${CODE}', '${run}', ${round}, 'fail', '${'a'.repeat(39)}${round}', 'task/00002001', true, 'OK', ` +
    `'${JSON.stringify(defects)}', 'claude_cli:opus', '+def slugify(s):', '${mode}', '${JSON.stringify(chk)}')`
  sql(
    `insert into tasks (id, created_at, schema_version, data_class, title, description, status, assignee, actor, updated_at, kind) values ` +
      `('${CODE}', now(), 1, 'founder_private', 'S20 e2e slugify', '', 'failed_qa', 'coding-workers', 'e2e', now(), 'code');` +
      `insert into runs (id, created_at, schema_version, data_class, task_id, attempt, status, started_at) values ` +
      `('${RUN1}', now(), 1, 'founder_private', '${CODE}', 1, 'succeeded', now()), ('${RUN2}', now(), 1, 'founder_private', '${CODE}', 2, 'succeeded', now());` +
      `insert into qa_reviews (id, created_at, schema_version, data_class, task_id, run_id, round, verdict, commit_sha, branch, tests_passed, tests_output, defects, reviewer, diff, mode, checked) values ` +
      review(QA1, RUN1, 1, 'full', [d1], []) +
      ', ' +
      review(QA2, RUN2, 2, 'verify', [d1, outside], checked) +
      ';',
  )
  await login(page)
  await page.goto(`/tasks/${CODE}`)
  const section = page.getByRole('region', { name: 'Engineering' })
  const r1 = section.getByTestId('qa-round-1')
  const r2 = section.getByTestId('qa-round-2')
  await expect(r2).toBeVisible()
  await expect(section.getByTestId('qa-mode-1')).toHaveText('full review')
  await expect(section.getByTestId('qa-mode-2')).toHaveText('verify')
  await expect(r1).not.toContainText('Defects checked')
  await expect(r2).toContainText('Defects checked')
  await expect(r2).toContainText('not fixed')
  await expect(r2).toContainText('D1 toy/slug.py:2 no unicode handling')
  await expect(r2).toContainText('still ASCII only')
  await expect(r2).toContainText('Outside this change (filed in the backlog)')
  await expect(r2).toContainText('imports are not sorted')
  await page.screenshot({ path: `${SHOTS}/verify-${info.project.name}.png`, fullPage: true })
  await axe(page)
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)
  expect(problems).toEqual([])
})

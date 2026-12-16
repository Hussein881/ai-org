import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, nav, sql } from './helpers'

const SHOTS = '../artifacts/screens/S23'
const TASK = '00000000-0000-4000-8000-000000002301'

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

const forget = () => sql(`delete from tasks where id = '${TASK}';`) // events are append-only and stay
test.beforeEach(forget)
test.afterEach(forget)

test('S23: the daily digest is in Briefings and stuck tasks are flagged on Activity', async ({ page }, info) => {
  mkdirSync(SHOTS, { recursive: true })
  const problems = watch(page)
  const stuck = (kind: string) =>
    `insert into events (id, created_at, schema_version, data_class, kind, actor, task_id, payload) values ` +
    `(gen_random_uuid()::text, now(), 1, 'founder_private', '${kind}', 'operations', '${TASK}', '{"silent_s": 1860, "limit_s": 1800}');`
  sql(
    // a finished row: a `running` one with nothing executing it would restart the worker
    `insert into tasks (id, created_at, schema_version, data_class, title, description, status, assignee, actor, updated_at, kind) ` +
      `values ('${TASK}', now(), 1, 'founder_private', 'S23 e2e quiet task', '', 'failed_execution', 'coding-workers', 'e2e', now(), 'code');` +
      stuck('task.stuck') +
      stuck('task.dead_lettered'),
  )
  await login(page)

  await nav(page, info, 'Activity')
  const log = page.getByRole('list', { name: 'Activity log' })
  await expect(log.getByText('Stuck: no activity for 31 m 0 s, requeued once').first()).toBeVisible()
  const dead = log.locator('[data-kind="task.dead_lettered"]').first()
  await expect(dead).toHaveAttribute('data-severity', 'error')
  await expect(dead.getByText('Stuck: no activity for 31 m 0 s, moved to the failed list')).toBeVisible()
  await expect(dead.getByRole('link', { name: 'S23 e2e quiet task' })).toBeVisible()
  await page.screenshot({ path: `${SHOTS}/activity-${info.project.name}.png`, fullPage: true })
  await axe(page)

  await page.goto('/briefings')
  await page.getByRole('button', { name: 'Write one now' }).click()
  await page.getByRole('link', { name: /On demand/ }).first().click()
  const digest = page.getByRole('region', { name: 'Daily digest' })
  for (const line of [/Done: \d+ task/, /Failed or blocked: \d+/, /Waiting on you: \d+ approval/, /Spend: \$/, /Chief of Staff \(7 days\)/, /Sign-in: /]) {
    await expect(digest.getByText(line)).toBeVisible()
  }
  await page.screenshot({ path: `${SHOTS}/digest-${info.project.name}.png`, fullPage: true })
  await axe(page)
  expect(problems).toEqual([])
})

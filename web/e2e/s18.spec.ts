import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, isPhone, nav, sql } from './helpers'

const SHOTS = '../artifacts/screens/S18'
const ID = (n: number) => `00000000-0000-4000-8000-00000000${String(n).padStart(4, '0')}`
const [ENG, CODE, QUOTA, ASK, RUN_ENG, RUN_CODE] = [ID(1801), ID(1802), ID(1803), ID(1804), ID(1811), ID(1812)]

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

const stepEvent = (actor: string, steps: object[], extra = '') =>
  `insert into events (id, created_at, schema_version, data_class, kind, actor, payload${extra ? ', task_id, run_id' : ''}) values ` +
  `(gen_random_uuid()::text, now(), 1, 'founder_private', 'run.step', '${actor}', '${JSON.stringify({ role: actor, steps })}'${extra ? `, ${extra}` : ''});`

const forget = () =>
  sql(
    `delete from model_usage where task_id in ('${ENG}','${CODE}'); delete from runs where task_id in ('${ENG}','${CODE}','${QUOTA}','${ASK}');` +
      `update tasks set parent_id = null where id = '${CODE}'; delete from tasks where id in ('${CODE}','${ENG}','${QUOTA}','${ASK}');`,
  )

// A task marked running with a run older than a minute and nothing executing it makes the worker
// restart itself (orphan check), so these rows start now and are removed as soon as a test ends.
test.beforeEach(forget)
test.afterEach(forget)

test('S18: Activity log filters, pages and updates live', async ({ page }, info) => {
  mkdirSync(SHOTS, { recursive: true })
  const problems = watch(page)
  const tag = `s18_${Date.now()}`
  sql(
    // enough older rows to need a second page; the newest lines come after them
    `insert into events (id, created_at, schema_version, data_class, kind, actor, payload) select gen_random_uuid()::text, now() - interval '1 hour', 1, 'public', 'message', 'ceo', '{}' from generate_series(1, 60);` +
      stepEvent('coding-workers', [{ tool: 'Edit', target: `app/${tag}.py`, ms: 4100, ok: true }, { tool: 'Bash', target: `pytest -q tests/${tag}`, ms: 900, ok: false }]) +
      `insert into events (id, created_at, schema_version, data_class, kind, actor, payload) values (gen_random_uuid()::text, now(), 1, 'public', 'run.failed', 'echo-worker', '{"reason":"${tag}"}');`,
  )
  await login(page)
  await nav(page, info, 'Activity')
  await expect(page.getByRole('heading', { name: 'Activity' })).toBeVisible()

  // the tool steps, as they would be watched: tool, path, time, result
  const log = page.getByRole('list', { name: 'Activity log' })
  await expect(log.getByText(`Edit app/${tag}.py (4.1 s, ok)`)).toBeVisible()
  await expect(log.getByText(`Bash pytest -q tests/${tag} (0.9 s, failed)`)).toBeVisible()
  await page.screenshot({ path: `${SHOTS}/activity-${info.project.name}.png`, fullPage: true })

  // severity filter: only the error line stays
  await page.getByRole('combobox', { name: 'Severity' }).click()
  await page.getByRole('option', { name: 'Error' }).click()
  await expect(log.getByText(`Edit app/${tag}.py`)).toBeHidden()
  await expect(log.locator('[data-kind="run.failed"]').first()).toBeVisible()
  await expect(log.locator('[data-severity="info"]')).toHaveCount(0)

  // kind + role filters narrow further; clearing brings everything back
  await page.getByRole('button', { name: 'Clear filters' }).click()
  await page.getByRole('combobox', { name: 'Role' }).click()
  await page.getByRole('option', { name: 'coding-workers' }).click()
  await expect(log.getByText(`Edit app/${tag}.py (4.1 s, ok)`)).toBeVisible()
  await expect(log.getByText('ceo message', { exact: true })).toHaveCount(0) // the filler lines are the CEO's, not this role's
  await page.getByRole('combobox', { name: 'Kind' }).click()
  await page.getByRole('option', { name: 'briefing' }).click()
  await expect(page.getByText('Nothing matches these filters.')).toBeVisible()
  await page.getByRole('button', { name: 'Clear filters' }).click()

  // paging: older lines load on request
  const before = await log.getByRole('listitem').count()
  await page.getByRole('button', { name: 'Load older' }).click()
  await expect.poll(() => log.getByRole('listitem').count()).toBeGreaterThan(before)

  // live: a new step shows up without a reload
  const live = `${tag}_live`
  sql(stepEvent('coding-workers', [{ tool: 'Write', target: `tests/${live}.py`, ms: 120, ok: true }]))
  await expect(log.getByText(`Write tests/${live}.py (0.1 s, ok)`)).toBeVisible({ timeout: 10_000 })

  await axe(page)
  expect(problems).toEqual([])
})

test('S18: Org page shows what each role does and why it waits; the task page shows its runs', async ({ page }, info) => {
  mkdirSync(SHOTS, { recursive: true })
  const problems = watch(page)
  const ago = (m: number) => `now() - interval '${m} minutes'`
  const task = (id: string, title: string, status: string, assignee: string, kind: string, extra = '', more = '') =>
    `insert into tasks (id, created_at, schema_version, data_class, title, description, status, assignee, actor, updated_at, kind${extra ? ', ' + extra : ''}) ` +
    `values ('${id}', now(), 1, 'founder_private', '${title}', '', '${status}', '${assignee}', 'e2e', now(), '${kind}'${more ? ', ' + more : ''});`
  sql(
    task(ENG, 'S18 e2e build the thing', 'running', 'engineering-director', 'engineering') +
      task(CODE, 'S18 e2e code it', 'running', 'coding-workers', 'code', 'parent_id', `'${ENG}'`) +
      task(QUOTA, 'S18 e2e needs quota', 'ready', 'ceo', 'work', 'retry_at, status_reason', `now() + interval '20 minutes', 'waiting_quota'`) +
      task(ASK, 'S18 e2e needs an answer', 'awaiting_info', 'chief-of-staff', 'work') +
      `insert into runs (id, created_at, schema_version, data_class, task_id, attempt, status, started_at) values ` +
      `('${RUN_ENG}', now(), 1, 'founder_private', '${ENG}', 1, 'running', ${ago(0)}), ('${RUN_CODE}', now(), 1, 'founder_private', '${CODE}', 1, 'running', ${ago(0)});` +
      stepEvent('coding-workers', [{ tool: 'Edit', target: 'app/s18.py', ms: 4100, ok: true }], `'${CODE}', '${RUN_CODE}'`) +
      `insert into model_usage (id, created_at, schema_version, data_class, provider, model, role, purpose, task_id, run_id, outcome, input_tokens, output_tokens, latency_ms, pricing_basis, reserved_at) values ` +
      `(gen_random_uuid()::text, now(), 1, 'public', 'claude_cli', 'sonnet', 'coding-workers', 'code', '${CODE}', '${RUN_CODE}', 'ok', 120, 45, 61000, 'subscription', ${ago(2)});`,
  )
  await login(page)
  await nav(page, info, 'Org chart')

  // working: the task, the latest step and a running clock; the sub-step is nested under its director
  // (the page holds a phone list and a canvas; only one of them is visible at a time)
  const see = (t: string | RegExp) => page.getByText(t).locator('visible=true').first()
  await expect(see('S18 e2e build the thing')).toBeVisible()
  await expect(see('S18 e2e code it')).toBeVisible()
  await expect(see(/Edit app\/s18\.py \(4\.1 s, ok\) · \d+ [ms]/)).toBeVisible()
  await expect(see(/coder · Edit app\/s18\.py/)).toBeVisible()
  // waiting: the reason is on the card (and in its accessible name)
  await expect(see('Waiting: quota')).toBeVisible()
  await expect(see('Waiting: question')).toBeVisible()
  await expect(page.getByRole('img', { name: 'Status: Waiting: quota' }).locator('visible=true').first()).toBeVisible()
  if (isPhone(info)) await expect(page.getByRole('list', { name: 'Running sub-steps' }).first()).toBeVisible()
  await page.screenshot({ path: `${SHOTS}/org-${info.project.name}.png`, fullPage: true })

  // the task page: a strip per run with time and tokens, and the tool steps
  await page.goto(`/tasks/${CODE}`)
  await expect(page.getByRole('heading', { name: 'S18 e2e code it' })).toBeVisible()
  const strip = page.getByTestId('run-strip')
  await expect(strip).toHaveCount(1)
  await expect(strip.getByText('Run 1')).toBeVisible()
  await expect(strip.getByText(/coding · coding-workers · 1 m 1 s · 120 in \/ 45 out/)).toBeVisible()
  await expect(page.getByRole('region', { name: 'Tool steps' }).getByText('coding-workers · Edit app/s18.py (4.1 s, ok)').first()).toBeVisible()
  await page.screenshot({ path: `${SHOTS}/task-${info.project.name}.png`, fullPage: true })
  await axe(page)
  expect(problems).toEqual([])
})

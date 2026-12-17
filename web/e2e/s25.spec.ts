import { expect, test, type Page, type TestInfo } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, isPhone, sql } from './helpers'

const SHOTS = '../artifacts/screens/S25'
// desktop and phone run in parallel: every row carries its run's id so one test's cleanup never
// deletes another's (purpose is at most 32 characters)
const runs: string[] = []
const newRun = () => {
  const r = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
  runs.push(r)
  return r
}
const purpose = (run: string) => `s25_${run}`

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

const j = (v: unknown) => JSON.stringify(v).replace(/'/g, "''")
const row = `now(), 1, 'public'`
const step = (key: string, title: string, assignee: string) => ({ key, title, description: title, assignee, depends_on: [] })

/** A CEO plan the Chief of Staff reviewed (2 points: one accepted, one rejected), a code task with
 *  file writes and a QA diff, and two CEO ↔ Engineering Director messages (not the pair S24 uses), all keyed by `run` so reruns never collide. */
function seed(run: string) {
  const PURPOSE = purpose(run)
  const id = (s: string) => `s25-${run}-${s}`
  const draft = { summary: 'Draft: one page site', risk: 'low', change: 'add', tasks: [step('a', 'Write the page', 'engineering-director')] }
  const final = { ...draft, summary: 'Final: one page site with a demo label', tasks: [...draft.tasks, step('b', 'Label the demo form', 'engineering-director')] }
  const critique = [
    { round: 1, point: 1, severity: 'major', step: 'a', issue: 'The contact form must say it sends nothing.', suggestion: 'Add a demo label.' },
    { round: 1, point: 2, severity: 'minor', step: 'a', issue: 'Consider a second page.', suggestion: 'Split the FAQ.' },
  ]
  const marks = [
    { round: 1, point: 1, mark: 'accepted', reason: 'Visitors must not think it sends.' },
    { round: 1, point: 2, mark: 'rejected', reason: 'One page is the brief.' },
  ]
  const diff = [
    'diff --git a/site/index.html b/site/index.html',
    '--- a/site/index.html',
    '+++ b/site/index.html',
    '@@ -1,2 +1,3 @@',
    '-<h1>Old</h1>',
    '+<h1>Consulting demo</h1>',
    '+<p>Demo form: nothing is sent.</p>',
  ].join('\n')
  sql(
    `insert into tasks (id, created_at, schema_version, data_class, title, description, status, assignee, actor, updated_at, kind) values
      ('${id('req')}', ${row}, 'Build the consulting demo site ${run}', '', 'done', 'ceo', 'founder', now(), 'plan_request'),
      ('${id('code')}', ${row}, 'Code the demo page ${run}', '', 'done', 'coding-workers', 'engineering-director', now(), 'code');
    insert into plans (id, created_at, schema_version, data_class, request_task_id, status, summary, body, risk_reasons, risk, board_verdict, approval_mode) values
      ('${id('plan')}', ${row}, '${id('req')}', 'approved', '${final.summary}', '${j(final)}', '[]', 'low', 'agree', 'headless');
    insert into deliberations (id, created_at, schema_version, data_class, request_task_id, plan_id, status, rounds, changed, cos_vendor, draft, critique, final, marks, calls, added_ms, ratings) values
      ('${id('del')}', ${row}, '${id('req')}', '${id('plan')}', 'reviewed', 1, true, 'codex', '${j(draft)}', '${j(critique)}', '${j(final)}', '${j(marks)}', '[]', 1200, '{}');
    insert into runs (id, created_at, schema_version, data_class, task_id, attempt, status, started_at, result) values
      ('${id('run')}', ${row}, '${id('code')}', 1, 'succeeded', now(), '${j({ verdict: 'pass', result: 'merged', merged_commit: 'abcdef1234567890' })}');
    insert into qa_reviews (id, created_at, schema_version, data_class, task_id, run_id, round, verdict, branch, tests_passed, tests_output, defects, reviewer, diff, commit_sha) values
      ('${id('qa')}', ${row}, '${id('code')}', '${id('run')}', 1, 'pass', 'org/demo', true, '', '[]', 'test', '${diff.replace(/'/g, "''")}', 'abcdef1234567890');
    insert into events (id, created_at, schema_version, data_class, kind, actor, task_id, payload) values
      (gen_random_uuid()::text, ${row}, 'run.step', 'worker', '${id('code')}', '${j({ role: 'coding-workers', purpose: PURPOSE, steps: [{ tool: 'Write', target: `site/${run}/index.html`, ok: true }] })}'),
      (gen_random_uuid()::text, ${row}, 'run.step', 'worker', '${id('code')}', '${j({ role: 'coding-workers', purpose: PURPOSE, steps: [{ tool: 'Edit', target: `site/${run}/app.css`, ok: true }] })}');
    insert into messages (id, created_at, schema_version, data_class, sender, recipient, purpose, body, evidence_refs, escalation) values
      (gen_random_uuid()::text, now() - interval '20 seconds', 1, 'public', 'ceo', 'engineering-director', '${PURPOSE}', 'Here is the draft plan ${run}.', '[]', false),
      (gen_random_uuid()::text, now() - interval '10 seconds', 1, 'public', 'engineering-director', 'ceo', '${PURPOSE}', 'Label the demo form ${run}.', '[]', false);`,
  )
}

test.afterEach(() => {
  for (const r of runs.splice(0))
    sql(
      `delete from qa_reviews where id like 's25-${r}-%'; delete from runs where id like 's25-${r}-%'; delete from deliberations where id like 's25-${r}-%';
       delete from plans where id like 's25-${r}-%'; delete from tasks where id like 's25-${r}-%'; delete from messages where purpose = '${purpose(r)}';`,
    )
})

async function openRole(page: Page, info: TestInfo, slug: string, name: string) {
  if (isPhone(info)) await page.getByRole('list', { name: 'Roles' }).getByRole('button').filter({ hasText: new RegExp(`^${name}`) }).click()
  else await page.locator(`.org-node[data-slug="${slug}"] .org-card`).click()
  const panel = page.getByTestId('role-panel')
  await expect(panel).toBeVisible()
  return panel
}

test('S25: a role card opens its workspace: plans with the Chief of Staff feedback, files and diffs, messages and log', async ({ page }, info) => {
  test.setTimeout(90_000) // three panels, the log and three axe scans
  mkdirSync(SHOTS, { recursive: true })
  const shot = (name: string) => page.screenshot({ path: `${SHOTS}/${name}-${info.project.name}.png` })
  const problems: string[] = []
  page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
  page.on('pageerror', (e) => problems.push(e.message))
  const run = newRun()
  const PURPOSE = purpose(run)
  seed(run)
  await login(page)
  await page.goto('/org')
  await expect(page.getByRole('heading', { name: 'Org chart', level: 1 })).toBeVisible()
  if (!isPhone(info)) await page.waitForTimeout(1200) // entrance timeline

  // CEO: the Plans tab opens first, with the Chief of Staff's verdict counts and the full exchange
  let panel = await openRole(page, info, 'ceo', 'CEO')
  await expect(panel.getByRole('tab', { name: /Plans/, selected: true })).toBeVisible()
  const plan = panel.getByRole('listitem').filter({ hasText: `Build the consulting demo site ${run}` })
  await expect(plan).toContainText('Chief of Staff: 2 points · 1 accepted · 1 rejected · plan changed')
  await expect(plan).toContainText('Board: agree')
  await plan.getByRole('button', { name: 'Steps (2)' }).click()
  await expect(plan).toContainText('Label the demo form')
  await plan.getByRole('button', { name: /Show the Chief of Staff's feedback/ }).click()
  await expect(plan).toContainText('The contact form must say it sends nothing.')
  await expect(plan).toContainText('One page is the brief.')
  await shot('ceo-plans')
  await axe(page)
  // its messages tab shows both sides
  await panel.getByRole('tab', { name: /Messages/ }).click()
  await expect(panel).toContainText(`Label the demo form ${run}.`)
  await page.keyboard.press('Escape')
  await expect(panel).toBeHidden()

  // Chief of Staff: the same plan, framed as the feedback it gave
  panel = await openRole(page, info, 'chief-of-staff', 'Chief of Staff')
  await expect(panel.getByRole('tab', { name: /Feedback/, selected: true })).toBeVisible()
  await expect(panel.getByRole('button', { name: /Show my feedback and the CEO's answers/ }).first()).toBeVisible()
  await page.keyboard.press('Escape')

  // Coding workers: files written and the code change with its coloured diff
  panel = await openRole(page, info, 'coding-workers', 'Coding Workers')
  await panel.getByRole('tab', { name: /Files/ }).click()
  await expect(panel).toContainText(`site/${run}/index.html`)
  await expect(panel).toContainText(`site/${run}/app.css`)
  const change = panel.getByRole('listitem').filter({ hasText: `Code the demo page ${run}` }).filter({ hasText: 'QA pass' })
  await expect(change.getByRole('list', { name: 'Files changed' })).toContainText('+2')
  await change.getByRole('button', { name: /View the diff/ }).click()
  await expect(change.locator('[data-kind="add"]').first()).toContainText('Consulting demo')
  await shot('coder-files')
  await axe(page)
  // its log tab: a row opens to the event's details
  await panel.getByRole('tab', { name: 'Log' }).click()
  const log = panel.getByRole('list', { name: /Transactions of/ })
  await log.getByRole('button').filter({ hasText: `site/${run}/app.css` }).first().click()
  await expect(panel.getByLabel(/Details of event/).first()).toContainText(PURPOSE)
  await page.keyboard.press('Escape')
  await expect(panel).toBeHidden()

  // the collapsible transaction log under the chart: closed, then every event with details
  const toggle = page.getByRole('button', { name: /Transaction log/ }).locator('visible=true')
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await toggle.click()
  const all = page.getByRole('list', { name: 'All transactions' }).locator('visible=true')
  await expect(all).toBeVisible()
  await all.getByRole('button').first().click()
  await expect(page.getByLabel(/Details of event/).locator('visible=true').first()).toBeVisible()
  await shot('org-log')
  await axe(page)
  await toggle.click() // leave it closed for other specs (the state is remembered)
  expect(problems).toEqual([])
})

test('S25: a conversation bubble is not rebuilt (no pop-in replay) when a new message arrives', async ({ page }, info) => {
  test.skip(isPhone(info), 'the canvas is desktop only')
  const PURPOSE = purpose(newRun())
  await login(page)
  await page.goto('/org')
  await expect(page.getByTestId('org-chart')).toBeVisible()
  await page.waitForTimeout(1200)
  const say = (from: string, to: string, body: string) =>
    sql(
      `insert into messages (id, created_at, schema_version, data_class, sender, recipient, purpose, body, evidence_refs, escalation) values (gen_random_uuid()::text, now(), 1, 'public', '${from}', '${to}', '${PURPOSE}', '${body}', '[]', false);
       insert into events (id, created_at, schema_version, data_class, kind, actor, payload) values (gen_random_uuid()::text, now(), 1, 'public', 'message', '${from}', '${j({ from, to, purpose: PURPOSE })}');`,
    )
  // a peer pair with no reporting line (QA and Chief of Staff): its bubble sits on a temporary curve
  say('qa', 'chief-of-staff', 'First note')
  const bubble = page.getByTestId('convo-bubble').filter({ hasText: 'First note' })
  await expect(bubble).toBeVisible({ timeout: 15_000 })
  await bubble.evaluate((el) => el.setAttribute('data-probe', 'kept'))
  // the reply flips the direction and later the pulse ends: the same element must stay mounted
  say('chief-of-staff', 'qa', 'Reply note')
  await expect(page.getByTestId('convo-bubble').filter({ hasText: 'Reply note' })).toBeVisible({ timeout: 15_000 })
  await expect(page.locator('[data-testid="convo-bubble"][data-probe="kept"]')).toContainText('Reply note')
  await page.waitForTimeout(4500) // MESSAGE_MS: the live pulse ends, the quiet curve stays
  await expect(page.locator('[data-testid="convo-bubble"][data-probe="kept"]')).toBeVisible()
})

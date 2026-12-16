import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, isPhone, sql } from './helpers'

const SHOTS = '../artifacts/screens/S24'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

const PURPOSE = 's24_e2e'
const msg = (from: string, to: string, body: string, secondsAgo: number) =>
  `insert into messages (id, created_at, schema_version, data_class, sender, recipient, purpose, body, evidence_refs, escalation) values (gen_random_uuid()::text, now() - interval '${secondsAgo} seconds', 1, 'public', '${from}', '${to}', '${PURPOSE}', '${body}', '[]', false);`
const ev = (kind: string, actor: string, payload: object) =>
  `insert into events (id, created_at, schema_version, data_class, kind, actor, payload) values (gen_random_uuid()::text, now(), 1, 'public', '${kind}', '${actor}', '${JSON.stringify(payload)}');`

// events are append-only (a DB trigger refuses deletes); the spec's few events are tagged with PURPOSE
test.afterEach(() => sql(`delete from messages where purpose = '${PURPOSE}';`))

// The live worker would write these rows; the spec writes them so the chart's reaction is deterministic.
test('S24: the org chart animates activity, runs a red request dot and opens the conversation', async ({ page }, info) => {
  mkdirSync(SHOTS, { recursive: true })
  const shot = (name: string) => page.screenshot({ path: `${SHOTS}/${name}-${info.project.name}.png` })
  const problems: string[] = []
  page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
  page.on('pageerror', (e) => problems.push(e.message))
  await login(page)
  await page.goto('/org')
  await expect(page.getByRole('heading', { name: 'Org chart', level: 1 })).toBeVisible()
  if (isPhone(info)) {
    // the phone keeps the plain list (the canvas is desktop only); the live feed still shows
    await expect(page.getByRole('list', { name: 'Roles' })).toBeVisible()
    await expect(page.getByRole('log', { name: 'Activity' })).toBeVisible()
    await axe(page)
    expect(problems).toEqual([])
    return
  }
  await expect(page.getByTestId('org-chart')).toBeVisible()
  await expect(page.getByLabel('Role states')).toContainText('idle')
  await page.waitForTimeout(1500) // the entrance timeline has finished

  sql(
    msg('ceo', 'chief-of-staff', 'Draft plan: pricing page, then checkout tests. Sanity-check scope?', 40) +
      msg('chief-of-staff', 'ceo', 'Ship the pricing page first; tests are the risk.', 3) +
      ev('message', 'chief-of-staff', { from: 'chief-of-staff', to: 'ceo', purpose: PURPOSE }) +
      ev('usage.recorded', 'claude_cli', { role: 'ceo', provider: 'claude_cli', purpose: PURPOSE }),
  )
  // a red request dot runs on the live link, and the role that called a model sparks
  await expect(page.locator('.react-flow__edge.edge-message[aria-label="Message from chief-of-staff to ceo"]')).toBeAttached({ timeout: 15_000 })
  await expect(page.locator('.flow-dots circle').first()).toBeAttached()
  await expect(page.locator('.org-node[data-slug="ceo"] .org-spark-label')).toHaveText('model call')
  // the conversation cloud shows the latest line and opens into the thread
  const cloud = page.getByRole('button', { name: /Conversation: CEO ↔ Chief of Staff/ })
  await expect(cloud).toContainText('Ship the pricing page first', { timeout: 10_000 })
  await shot('activity')
  await cloud.click()
  const thread = page.getByRole('dialog', { name: /Conversation: CEO ↔ Chief of Staff/ })
  // other specs may leave messages between these roles; the two written here are the newest
  const items = thread.getByRole('list', { name: 'Messages' }).getByRole('listitem')
  await expect(items.last()).toContainText('Ship the pricing page first')
  await expect(thread).toContainText('Sanity-check scope?')
  const texts = await items.allInnerTexts()
  expect(texts.findIndex((t) => t.includes('Sanity-check scope?'))).toBeLessThan(texts.length - 1) // older, above
  await expect(thread.getByRole('button', { name: 'Close conversation' })).toBeFocused()
  await shot('conversation')
  await axe(page)
  await page.keyboard.press('Escape')
  await expect(thread).toBeHidden()
  await expect(cloud).toBeFocused() // keyboard focus returns to the cloud

  // an escalation lights its line red and labelled; a task handoff travels its reporting line
  sql(
    ev('message', 'qa', { from: 'qa', to: 'founder', escalation: true, purpose: PURPOSE }) +
      ev('task.created', 'ceo', { title: 'S24 handoff', assignee: 'engineering-director', purpose: PURPOSE }),
  )
  await expect(page.locator('.react-flow__edge.edge-escalation[aria-label="Escalation from qa to founder"]')).toBeAttached({ timeout: 15_000 })
  await expect(page.locator('.react-flow__edge[aria-label="Task handoff from ceo to engineering-director"]')).toBeAttached()
  await expect(page.locator('.org-node[data-slug="engineering-director"] .org-spark-label')).toHaveText('new task')

  // reduced motion: the moving dots are hidden, the coloured line alone shows the link
  await page.emulateMedia({ reducedMotion: 'reduce' })
  sql(ev('message', 'chief-of-staff', { from: 'chief-of-staff', to: 'ceo', purpose: PURPOSE }))
  await expect(page.locator('.react-flow__edge.edge-message[aria-label="Message from chief-of-staff to ceo"]')).toBeAttached({ timeout: 15_000 })
  await expect(page.locator('.flow-dots').first()).toBeHidden()
  expect(problems).toEqual([])
})

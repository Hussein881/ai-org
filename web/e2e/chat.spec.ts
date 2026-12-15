import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { axe, isPhone, nav } from './helpers'

const SHOTS = '../artifacts/screens/S07'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()
}

test('S07: talk to the organization from any page', async ({ page }, info) => {
  const problems: string[] = []
  page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
  page.on('pageerror', (e) => problems.push(e.message))
  await login(page)

  const panel = isPhone(info) ? page.getByRole('dialog', { name: /chat/i }) : page.getByRole('complementary', { name: 'Chat' })
  const box = () => panel.getByRole('textbox', { name: 'Message to the organization' })
  const say = async (text: string) => {
    await box().fill(text)
    await box().press('Enter')
  }

  await page.getByRole('button', { name: 'Chat with the organization' }).click()
  await expect(box()).toBeVisible()
  await axe(page)

  // "ask Engineering to ..." creates a task the board shows
  const what = `look at flaky ${info.project.name} ${Date.now()}`
  await say(`ask Engineering to ${what}`)
  await expect(panel.getByText(`Done: I asked Engineering Director to “${what}”`, { exact: false })).toBeVisible({ timeout: 20_000 })
  await expect(panel.getByRole('link', { name: new RegExp(what) })).toBeVisible()

  // a question gets a reply that cites real records (no model is connected in the e2e stack: the
  // reply is the records digest, which still carries the refs)
  await say('what happened overnight?')
  await expect(panel.getByText('Thinking…')).toHaveCount(0, { timeout: 30_000 })
  await expect(panel.getByRole('list', { name: 'Records cited' }).last().getByRole('link').first()).toBeVisible()

  mkdirSync(SHOTS, { recursive: true })
  await page.screenshot({ path: `${SHOTS}/chat-${info.project.name}.png` })

  // @CEO routes to the CEO
  await say('@CEO hello')
  await expect(panel.getByText('CEO', { exact: true }).first()).toBeVisible()
  await expect(panel.getByText('Thinking…')).toHaveCount(0, { timeout: 30_000 })

  // "Correct this" attaches the correction to the selected reply
  await panel.getByRole('button', { name: 'Correct this' }).last().click()
  await expect(panel.getByText('Correcting:')).toBeVisible()
  const recorded = panel.getByText(/Recorded your correction/)
  const before = await recorded.count() // earlier runs leave their replies in the same database
  await say('correct: be shorter')
  await expect(recorded).toHaveCount(before + 1, { timeout: 20_000 })
  await expect(panel.getByText('Correcting:')).toHaveCount(0)

  // the conversation is persisted and the panel is available on other pages
  await page.reload()
  if (!isPhone(info)) await expect(panel.getByText(`ask Engineering to ${what}`)).toBeVisible()
  else {
    await page.getByRole('button', { name: 'Chat with the organization' }).click()
    await expect(panel.getByText(`ask Engineering to ${what}`)).toBeVisible()
    await panel.getByRole('button', { name: 'Close chat' }).click()
  }
  await nav(page, info, 'Tasks')
  // since S09 the Director also dispatches a coding task with the same title: check the request itself
  const request = page.getByRole('main').getByRole('link', { name: new RegExp(what) }).filter({ hasText: 'engineering-director' })
  await expect(request).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)
  expect(problems).toEqual([])
})

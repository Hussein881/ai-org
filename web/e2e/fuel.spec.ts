import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'

const SHOTS = '../artifacts/screens/S03'
const serious = (v: { impact?: string | null }[]) => v.filter((x) => ['serious', 'critical'].includes(x.impact ?? ''))

for (const scheme of ['light', 'dark'] as const) {
  test(`fuel gauges and role usage (${scheme})`, async ({ page }, info) => {
    mkdirSync(SHOTS, { recursive: true })
    const problems: string[] = []
    page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !m.text().includes('401 (Unauthorized)') && problems.push(m.text()))
    page.on('pageerror', (e) => problems.push(e.message))
    await page.emulateMedia({ colorScheme: scheme })
    await page.addInitScript((s) => localStorage.setItem('theme', s), scheme)
    await page.goto('/login')
    await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
    await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('status').filter({ hasText: 'Live' })).toBeVisible()

    const phone = info.project.name === 'phone'
    // one compact control in the header; its name says how the providers are doing
    const fuel = page.getByRole('button', { name: /^Fuel: / })
    await expect(fuel).toBeVisible()
    await page.screenshot({ path: `${SHOTS}/gauges-${info.project.name}-${scheme}.png` })
    expect(serious((await new AxeBuilder({ page }).analyze()).violations)).toEqual([])

    // the popover lists every provider with full labels, including the disabled one
    await fuel.click()
    const sheet = page.getByRole('dialog')
    await expect(sheet.getByRole('region', { name: 'OpenAI' })).toContainText('Disabled')
    await expect(sheet.getByRole('region', { name: 'Claude API' })).toContainText('$')
    await expect(sheet.getByRole('region', { name: 'Claude subscription' })).toContainText(/per 5 hours|today/)
    for (const n of ['Codex', 'Gemini', 'OpenRouter']) await expect(sheet.getByRole('region', { name: new RegExp(n) })).toBeVisible()
    await page.waitForTimeout(600)
    await page.screenshot({ path: `${SHOTS}/gauges-open-${info.project.name}-${scheme}.png` })
    expect(serious((await new AxeBuilder({ page }).analyze()).violations)).toEqual([])
    await page.keyboard.press('Escape')
    await expect(sheet).toBeHidden()

    // role drawer shows the route and today's calls
    if (!phone) {
      await page.goto('/org')
      await page.getByRole('button', { name: /^CEO/ }).click()
      const drawer = page.getByRole('dialog')
      await drawer.getByRole('tab', { name: 'About' }).click() // S25: route and calls sit under About
      await expect(drawer.getByText('Calls today', { exact: true })).toBeVisible()
      await expect(drawer.getByText('codex_cli / default')).toBeVisible()
    }
    expect(problems).toEqual([])
  })
}

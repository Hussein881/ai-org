import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

for (const scheme of ['light', 'dark'] as const) {
  test(`loads in ${scheme} mode with no axe violations or console errors`, async ({ page }) => {
    const errors: string[] = []
    page.on('console', (message) => message.type() === 'error' && errors.push(message.text()))
    page.on('pageerror', (error) => errors.push(error.message))

    await page.emulateMedia({ colorScheme: scheme })
    await page.goto('/')
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()

    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
    expect(errors).toEqual([])
  })
}

test('the theme toggle works from the keyboard and survives a reload', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' })
  await page.goto('/')
  await page.getByRole('button', { name: 'Switch to dark mode' }).focus()
  await page.keyboard.press('Enter')
  await expect(page.locator('html')).toHaveClass(/dark/)
  await page.reload()
  await expect(page.locator('html')).toHaveClass(/dark/)
})

test('the desktop header reads brand, links, theme from left to right', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  await page.emulateMedia({ colorScheme: 'light' })
  await page.goto('/')
  const left = async (role: 'link' | 'button', name: string) =>
    (await page.getByRole('banner').getByRole(role, { name }).boundingBox())!.x
  const brand = await left('link', 'Acme AI Partners')
  const first = await left('link', 'Demos')
  const last = await left('link', 'Contact')
  const theme = await left('button', 'Switch to dark mode')
  expect(brand).toBeLessThan(first)
  expect(last).toBeLessThan(theme)
})

test('a phone can open the menu and jump to a section', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 640 })
  await page.goto('/')
  await page.getByRole('button', { name: 'Menu' }).click()
  await page.getByRole('link', { name: 'FAQ' }).click()
  await expect(page.getByRole('heading', { name: 'FAQ' })).toBeInViewport()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
})

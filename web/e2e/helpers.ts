import AxeBuilder from '@axe-core/playwright'
import { expect, type Page, type TestInfo } from '@playwright/test'

export const serious = (v: { impact?: string | null }[]) => v.filter((x) => ['serious', 'critical'].includes(x.impact ?? ''))
export const axe = async (page: Page) => expect(serious((await new AxeBuilder({ page }).analyze()).violations)).toEqual([])
export const isPhone = (info: TestInfo) => info.project.name === 'phone'

/** Follow a main-navigation link; on phones the links live in the "Open menu" sheet. */
export async function nav(page: Page, info: TestInfo, label: string) {
  if (isPhone(info)) await page.getByRole('button', { name: 'Open menu' }).click()
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: label, exact: true }).click()
}

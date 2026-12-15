import AxeBuilder from '@axe-core/playwright'
import { expect, type Page, type TestInfo } from '@playwright/test'
import { execFileSync } from 'node:child_process'

/** Every CEO request now costs a planning call, and the fake providers keep the real daily limits,
 *  so specs that ask the CEO start from an empty ledger (as `e2e-stack.sh up` does once).
 *  Only ever touches the throwaway e2e database. */
export const emptyLedger = () => sql('delete from model_usage; delete from provider_quota;')

/** A role may escalate to the founder 3 times a day, and the e2e database outlives a run. */
export const forgetEscalations = () => sql('delete from messages where escalation;')

/** The S12 spec registers a fixture department; remove it (and its org nodes) so runs and other specs start clean. */
export const forgetDepartments = () =>
  sql(
    "delete from role_versions where role_id in (select id from roles where department_id is not null);" +
      "delete from roles where department_id is not null;" +
      "delete from departments;" +
      "delete from approvals where kind = 'department';",
  )

const sql = (statement: string) => {
  execFileSync('docker', ['exec', 'aiorg-e2e-postgres-1', 'psql', '-U', 'aiorg', '-d', 'aiorg', '-qc', statement])
}

export const serious = (v: { impact?: string | null }[]) => v.filter((x) => ['serious', 'critical'].includes(x.impact ?? ''))
export const axe = async (page: Page) => expect(serious((await new AxeBuilder({ page }).analyze()).violations)).toEqual([])
export const isPhone = (info: TestInfo) => info.project.name === 'phone'

/** Follow a main-navigation link; on phones the links live in the "Open menu" sheet. */
export async function nav(page: Page, info: TestInfo, label: string | RegExp) {
  if (isPhone(info)) await page.getByRole('button', { name: 'Open menu' }).click()
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: label, exact: true }).click()
}

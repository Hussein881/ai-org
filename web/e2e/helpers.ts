import AxeBuilder from '@axe-core/playwright'
import { expect, type Page, type TestInfo } from '@playwright/test'
import { execFileSync } from 'node:child_process'

/** Every CEO request now costs a planning call, and the fake providers keep the real daily limits,
 *  so specs that ask the CEO start from an empty ledger (as `e2e-stack.sh up` does once).
 *  Only ever touches the throwaway e2e database. */
export const emptyLedger = () => sql('delete from model_usage; delete from provider_quota;')

/** S17: the autonomy level (default headless). Specs that walk the Board + founder path set
 *  approve_all; the e2e database outlives a run, so each spec sets what it needs. */
export const setAutonomy = (level: 'headless' | 'risk_gated' | 'approve_all') =>
  sql(
    "insert into app_settings (key, value, actor, updated_at) values ('autonomy', " +
      `'{"level": "${level}"}', 'e2e', now()) on conflict (key) do update set value = excluded.value, updated_at = now();`,
  )

/** S17: forget the budget and prompt edits a spec made (back to the defaults, v1 only). */
export const resetSettings = () =>
  sql("delete from app_settings where key = 'budgets'; delete from prompts where version > 1;")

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

/** S13: the e2e worker never measures the host (operations are off), so the spec writes what the
 *  live worker would: a fresh health snapshot and one completed backup + restore test. */
export const seedHealth = (cliAuth: object[] = []) => {
  const snap = {
    cli_auth: cliAuth,
    taken_at: new Date().toISOString(),
    disk: { total_mb: 236_000, free_mb: 180_000 },
    memory: { MemTotal: 15_800, MemAvailable: 9_200, SwapTotal: 4_000, SwapFree: 3_900 },
    load: [0.42, 0.35, 0.3],
    cpus: 4,
    logs: [{ name: 'aiorg-worker.log', bytes: 1_250_000 }],
    listeners: [
      { address: '0.0.0.0', port: 22, scope: 'any' },
      { address: '100.66.205.39', port: 8000, scope: 'tailnet' },
    ],
    backups: { count: 1, newest: '20261215T033000Z', newest_bytes: 139_264, total_bytes: 139_264 },
  }
  const ev = (kind: string, payload: object) =>
    `insert into events (id, created_at, schema_version, data_class, kind, actor, payload) values ` +
    `(gen_random_uuid()::text, now(), 1, 'public', '${kind}', 'operations', '${JSON.stringify(payload)}');`
  sql(
    `delete from app_settings where key = 'system_health';` +
      `insert into app_settings (key, value, actor, updated_at) values ('system_health', '${JSON.stringify(snap)}', 'worker', now());` +
      ev('backup.completed', { stamp: '20261215T033000Z', bytes: 139_264, rows: 904, revision: '0010' }) +
      ev('restore_test.completed', { stamp: '20261215T033000Z', tables: 24, rows: 904, artifact_files: 6, seconds: 3.6 }),
  )
}

export const sql = (statement: string) => {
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

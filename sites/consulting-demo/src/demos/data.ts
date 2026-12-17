/** Synthetic test runs. No real boards, clients or measurements. */
export type Result = 'Pass' | 'Fail'

export interface TestRun {
  id: string
  week: number
  board: string
  test: string
  result: Result
}

export const BOARDS = ['Power board', 'Sensor board', 'Radio board'] as const

/** Week 3 has no runs and the radio board has no failures, so both empty states can be reached. */
export const WEEKS = [1, 2, 3] as const

export const RUNS: readonly TestRun[] = [
  { id: 'R-101', week: 1, board: 'Power board', test: 'Rail voltage', result: 'Pass' },
  { id: 'R-102', week: 1, board: 'Power board', test: 'Load step', result: 'Fail' },
  { id: 'R-103', week: 1, board: 'Sensor board', test: 'Calibration', result: 'Pass' },
  { id: 'R-104', week: 1, board: 'Radio board', test: 'Link check', result: 'Pass' },
  { id: 'R-201', week: 2, board: 'Power board', test: 'Load step', result: 'Pass' },
  { id: 'R-202', week: 2, board: 'Sensor board', test: 'Calibration', result: 'Fail' },
  { id: 'R-203', week: 2, board: 'Sensor board', test: 'Bus scan', result: 'Pass' },
  { id: 'R-204', week: 2, board: 'Radio board', test: 'Link check', result: 'Pass' },
]

/** A fixed template, not a model. Returns null when the week has no runs. */
export function draftReport(week: number, runs: readonly TestRun[] = RUNS): string[] | null {
  const inWeek = runs.filter((run) => run.week === week)
  if (inWeek.length === 0) return null
  const failed = inWeek.filter((run) => run.result === 'Fail')
  return [
    `Week ${week}: ${inWeek.length} test runs, ${inWeek.length - failed.length} passed, ${failed.length} failed.`,
    failed.length === 0
      ? 'No failures to follow up.'
      : `Follow up: ${failed.map((run) => `${run.board}, ${run.test} (${run.id})`).join('; ')}.`,
    'An engineer checks this draft before it is shared.',
  ]
}

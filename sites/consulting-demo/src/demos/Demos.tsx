import { useRef, useState } from 'react'

import { SelectField } from '@/components/SelectField'
import { Button } from '@/components/ui/button'
import { BOARDS, draftReport, RUNS, WEEKS } from '@/demos/data'
import { useSampleLoad } from '@/demos/useSampleLoad'

const ALL_BOARDS = 'All boards'
const ALL_RESULTS = 'All results'

function RunDashboard() {
  const [board, setBoard] = useState(ALL_BOARDS)
  const [result, setResult] = useState(ALL_RESULTS)
  const runs = RUNS.filter(
    (run) => (board === ALL_BOARDS || run.board === board) && (result === ALL_RESULTS || run.result === result),
  )

  return (
    <article aria-labelledby="dashboard-title" className="min-w-0 rounded-lg border border-border p-4">
      <h3 id="dashboard-title" className="font-semibold">
        Test-run dashboard
      </h3>
      <div className="mt-3 flex flex-wrap gap-3">
        <SelectField label="Board" value={board} options={[ALL_BOARDS, ...BOARDS]} onChange={setBoard} />
        <SelectField label="Result" value={result} options={[ALL_RESULTS, 'Pass', 'Fail']} onChange={setResult} />
      </div>
      <p role="status" className="mt-3 text-sm text-muted-foreground">
        Showing {runs.length} of {RUNS.length} runs
      </p>
      {runs.length === 0 ? (
        <div className="mt-3 rounded-lg bg-muted p-4 text-sm">
          <p>No runs match these filters.</p>
          <Button
            variant="outline"
            className="mt-2"
            onClick={() => {
              setBoard(ALL_BOARDS)
              setResult(ALL_RESULTS)
            }}
          >
            Clear filters
          </Button>
        </div>
      ) : (
        <div tabIndex={0} role="region" aria-label="Test runs table" className="mt-3 overflow-x-auto">
          <table className="w-full text-left font-mono text-xs">
            <thead>
              <tr className="border-b border-border">
                {['Run', 'Board', 'Test', 'Result'].map((heading) => (
                  <th key={heading} scope="col" className="py-2 pr-3 font-medium">
                    {heading}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => (
                <tr key={run.id} className="border-b border-border">
                  <td className="py-2 pr-3 whitespace-nowrap">{run.id}</td>
                  <td className="py-2 pr-3">{run.board}</td>
                  <td className="py-2 pr-3">{run.test}</td>
                  <td className={run.result === 'Fail' ? 'py-2 font-bold' : 'py-2'}>{run.result}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </article>
  )
}

function ReportDraft() {
  const [week, setWeek] = useState(`Week ${WEEKS[0]}`)
  const lines = draftReport(Number(week.replace('Week ', '')))

  return (
    <article aria-labelledby="report-title" className="min-w-0 rounded-lg border border-border p-4">
      <h3 id="report-title" className="font-semibold">
        Report draft
      </h3>
      <p className="mt-1 text-sm text-muted-foreground">Built from a fixed template. No AI model runs on this page.</p>
      <div className="mt-3 flex">
        <SelectField label="Week" value={week} options={WEEKS.map((n) => `Week ${n}`)} onChange={setWeek} />
      </div>
      <div aria-live="polite" className="mt-3 rounded-lg bg-muted p-4 text-sm">
        {lines ? (
          lines.map((line) => (
            <p key={line} className="not-first:mt-2">
              {line}
            </p>
          ))
        ) : (
          <p>No test runs in this week, so there is nothing to draft.</p>
        )}
      </div>
    </article>
  )
}

export function Demos() {
  const { status, reload, simulateError } = useSampleLoad()
  const simulateButton = useRef<HTMLButtonElement>(null)

  return (
    <div className="mt-4">
      <p className="font-mono text-sm text-muted-foreground">Sample data: synthetic test runs.</p>
      <div className="mt-4">
        {status === 'loading' && (
          <p role="status" className="rounded-lg bg-muted p-4 text-sm">
            Loading sample data…
          </p>
        )}
        {status === 'error' && (
          <div role="alert" className="rounded-lg border border-border p-4 text-sm">
            <p>The sample data did not load. This is a simulated error.</p>
            <Button
              className="mt-2"
              onClick={() => {
                reload()
                // This button is about to disappear; keep keyboard focus in the demo.
                simulateButton.current?.focus()
              }}
            >
              Try again
            </Button>
          </div>
        )}
        {status === 'ready' && (
          <div className="grid gap-4 md:grid-cols-2">
            <RunDashboard />
            <ReportDraft />
          </div>
        )}
      </div>
      <Button ref={simulateButton} variant="outline" className="mt-4" onClick={simulateError}>
        Simulate a load error
      </Button>
    </div>
  )
}

import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { CosEffectiveness } from '@/lib/api'
import { CosCard, pct, secs } from './UsagePage'

const none = { plans: 0, steps: 0, qa_first_pass_pct: null, failed_steps_pct: null, corrections: 0 }
const base: CosEffectiveness = {
  plans: 0, reviewed: 0, not_reviewed: 0, same_vendor: 0, points: 0, accepted: 0, acceptance_pct: null, changed_pct: null,
  added_ms_p50: null, added_ms_p95: null, codex_calls: 0, changed_outcomes: none, unchanged_outcomes: none,
  thumbs_up: 0, thumbs_down: 0, thumbs_up_pct: null, recommendation: null,
}

describe('CosCard', () => {
  it('shows an empty state before any plan', () => {
    render(<CosCard m={base} />)
    expect(screen.getByText(/No plans yet/)).toBeInTheDocument()
    expect(screen.queryByText('Recommendation')).not.toBeInTheDocument()
  })

  it('shows the metrics, the downstream comparison and the recommendation', () => {
    render(
      <CosCard
        m={{
          ...base, plans: 34, reviewed: 32, not_reviewed: 2, same_vendor: 1, points: 80, accepted: 8, acceptance_pct: 10,
          changed_pct: 12.5, added_ms_p50: 41000, added_ms_p95: 95000, codex_calls: 70, thumbs_up: 3, thumbs_down: 1, thumbs_up_pct: 75,
          changed_outcomes: { ...none, plans: 4, qa_first_pass_pct: 50 }, unchanged_outcomes: { ...none, plans: 28, qa_first_pass_pct: 54 },
          recommendation: 'The Chief of Staff changed little: consider narrowing it.',
        }}
      />,
    )
    expect(screen.getByText(/32 of 34 plans reviewed/)).toBeInTheDocument()
    expect(screen.getByText('10%')).toBeInTheDocument()
    expect(screen.getByText('41.0 s')).toBeInTheDocument()
    expect(screen.getByRole('row', { name: /Changed by the CoS/ })).toHaveTextContent('50%')
    expect(screen.getByRole('status')).toHaveTextContent('consider narrowing it')
  })
})

describe('formatters', () => {
  it('show a dash for no data', () => {
    expect(pct(null)).toBe('—')
    expect(secs(undefined)).toBe('—')
    expect(pct(14.6)).toBe('15%')
  })
})

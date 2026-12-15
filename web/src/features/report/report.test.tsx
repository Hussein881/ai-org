import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api } from '@/lib/api'
import { ReportPage } from './ReportPage'

const wrap = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <ReportPage />
    </QueryClientProvider>,
  )
}
afterEach(() => vi.restoreAllMocks())

describe('ReportPage', () => {
  it('renders the report as Markdown and never raw HTML', async () => {
    vi.spyOn(api, 'finalReport').mockResolvedValue({
      available: true,
      text: '## Executive result\n\nVerdict: PARTIAL\n\n<script>alert(1)</script>\n\n- one\n- two\n',
      updated_at: new Date().toISOString(),
    })
    const { container } = wrap()
    expect(await screen.findByRole('heading', { name: 'Executive result' })).toBeInTheDocument()
    expect(screen.getByText('Verdict: PARTIAL')).toBeInTheDocument()
    expect(container.querySelector('script')).toBeNull()
    expect(screen.getAllByRole('listitem')).toHaveLength(2)
  })

  it('says so when the report is not in this build', async () => {
    vi.spyOn(api, 'finalReport').mockResolvedValue({ available: false, text: '', updated_at: null })
    wrap()
    expect(await screen.findByText(/not part of this build yet/)).toBeInTheDocument()
  })

  it('shows an error with a retry', async () => {
    vi.spyOn(api, 'finalReport').mockRejectedValue(new ApiError(500, 'boom'))
    wrap()
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load the final report: boom')
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('shows a loading state first', () => {
    vi.spyOn(api, 'finalReport').mockReturnValue(new Promise(() => {}))
    wrap()
    expect(screen.getByLabelText('Loading the final report')).toBeInTheDocument()
  })
})

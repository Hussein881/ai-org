import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { TaskOutput, taskOutput } from './TaskOutput'

const ev = (kind: string, payload: Record<string, unknown> = {}) => ({ kind, payload })

describe('taskOutput', () => {
  it('returns the latest run output: a model reply with who wrote it', () => {
    const out = taskOutput([
      ev('run.output', { echo: 'old' }),
      ev('run.output', { reply: 'Checklist:\n1. Ship', provider: 'anthropic_api', model: 'claude-sonnet-5-5', source: 'model' }),
      ev('run.finished'),
    ])
    expect(out).toEqual({ kind: 'model', text: 'Checklist:\n1. Ship', by: 'anthropic_api / claude-sonnet-5-5' })
  })

  it('marks an echo as no work done, and ignores odd payloads', () => {
    expect(taskOutput([ev('run.output', { echo: 'Step a' })])).toEqual({ kind: 'echo', text: 'Step a' })
    expect(taskOutput([ev('run.output', { reply: 42 })])).toBeNull()
    expect(taskOutput([ev('task.created')])).toBeNull()
  })

  it('labels a fallback reply as a placeholder', () => {
    expect(taskOutput([ev('run.output', { reply: 'Received: x', source: 'fallback' })])?.kind).toBe('fallback')
  })
})

describe('TaskOutput', () => {
  it('shows the reply with line breaks kept and names the model', () => {
    render(
      <TaskOutput
        events={[ev('run.output', { reply: 'Line one\nLine two', provider: 'claude_cli', model: 'sonnet', source: 'model' })]}
      />,
    )
    expect(screen.getByRole('region', { name: 'Output' })).toBeInTheDocument()
    expect(screen.getByText(/Line one\s+Line two/)).toHaveClass('whitespace-pre-wrap')
    expect(screen.getByText(/Written by the model · claude_cli \/ sonnet/)).toBeInTheDocument()
  })

  it('says plainly when no model did the work', () => {
    render(<TaskOutput events={[ev('run.output', { echo: 'Step a' })]} />)
    expect(screen.getByText(/did no work/)).toBeInTheDocument()
  })

  it('renders nothing before there is output', () => {
    const { container } = render(<TaskOutput events={[ev('task.created')]} />)
    expect(container).toBeEmptyDOMElement()
  })
})

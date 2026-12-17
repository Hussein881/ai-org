import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it } from 'vitest'

import { CaseStudies } from './case-studies/CaseStudies'
import { draftReport } from './demos/data'
import { Demos } from './demos/Demos'

afterEach(cleanup)

const loaded = () => screen.findByRole('article', { name: 'Test-run dashboard' })

it('shows loading, then filters runs down to an empty state and back', async () => {
  render(<Demos />)
  expect(screen.getByText('Loading sample data…')).toBeInTheDocument()
  const dashboard = within(await loaded())

  await userEvent.selectOptions(dashboard.getByLabelText('Board'), 'Radio board')
  expect(dashboard.getByText('Showing 2 of 8 runs')).toBeInTheDocument()
  await userEvent.selectOptions(dashboard.getByLabelText('Result'), 'Fail')
  expect(dashboard.getByText('No runs match these filters.')).toBeInTheDocument()
  await userEvent.click(dashboard.getByRole('button', { name: 'Clear filters' }))
  expect(dashboard.getByText('Showing 8 of 8 runs')).toBeInTheDocument()
})

it('shows a simulated error, keeps focus on retry and recovers', async () => {
  render(<Demos />)
  await userEvent.click(screen.getByRole('button', { name: 'Simulate a load error' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('simulated error')
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(screen.getByRole('button', { name: 'Simulate a load error' })).toHaveFocus()
  expect(await loaded()).toBeInTheDocument()
})

it('drafts a report from the template and says when a week has no runs', async () => {
  expect(draftReport(1)?.[0]).toBe('Week 1: 4 test runs, 3 passed, 1 failed.')
  expect(draftReport(3)).toBeNull()
  render(<Demos />)
  await loaded()
  await userEvent.selectOptions(screen.getByLabelText('Week'), 'Week 3')
  expect(screen.getByText(/nothing to draft/)).toBeInTheDocument()
})

it('filters the example case studies and has an empty state', async () => {
  render(<CaseStudies />)
  expect(screen.getAllByText('Illustrative example')).toHaveLength(2)
  await userEvent.selectOptions(screen.getByLabelText('Industry'), 'Robotics')
  expect(screen.getAllByRole('listitem')).toHaveLength(1)
  await userEvent.selectOptions(screen.getByLabelText('Capability'), 'Dashboards')
  expect(screen.getByText('No examples match this industry and capability.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
  expect(screen.getAllByRole('listitem')).toHaveLength(2)
})

it('opens a labeled detail dialog and closes it on Escape', async () => {
  render(<CaseStudies />)
  const trigger = screen.getByRole('button', { name: 'Details: Board bring-up' })
  await userEvent.click(trigger)
  const dialog = await screen.findByRole('dialog', { name: 'Board bring-up' })
  expect(within(dialog).getByText('Illustrative example')).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

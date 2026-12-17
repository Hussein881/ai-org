import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it } from 'vitest'

import { App } from './App'
import { SECTIONS } from './sections'

afterEach(() => {
  cleanup()
  localStorage.clear()
  document.documentElement.classList.remove('dark')
})

it('toggles the theme and remembers the choice', async () => {
  render(<App />)
  await userEvent.click(screen.getByRole('button', { name: 'Switch to dark mode' }))
  expect(document.documentElement).toHaveClass('dark')
  expect(localStorage.getItem('theme')).toBe('dark')

  await userEvent.click(screen.getByRole('button', { name: 'Switch to light mode' }))
  expect(document.documentElement).not.toHaveClass('dark')
  expect(localStorage.getItem('theme')).toBe('light')
})

it('links every navigation item to a section on the page', () => {
  render(<App />)
  const links = within(screen.getByRole('navigation', { name: 'Page sections' })).getAllByRole('link')
  expect(links).toHaveLength(SECTIONS.length)
  for (const link of links) {
    expect(document.querySelector(`section${link.getAttribute('href')}`)).not.toBeNull()
  }
})

it('tabs through the header in its visual order: brand, links, theme', async () => {
  render(<App />)
  await userEvent.tab() // skip link
  await userEvent.tab()
  expect(screen.getByRole('link', { name: 'Acme AI Partners' })).toHaveFocus()
  await userEvent.tab() // menu button, hidden by CSS from md up
  for (const { label } of SECTIONS) {
    await userEvent.tab()
    expect(screen.getByRole('link', { name: label })).toHaveFocus()
  }
  await userEvent.tab()
  expect(screen.getByRole('button', { name: 'Switch to dark mode' })).toHaveFocus()
})

it('opens the phone menu and closes it on Escape or a choice', async () => {
  render(<App />)
  const menu = screen.getByRole('button', { name: 'Menu' })

  await userEvent.click(menu)
  expect(menu).toHaveAttribute('aria-expanded', 'true')
  await userEvent.keyboard('{Escape}')
  expect(menu).toHaveAttribute('aria-expanded', 'false')
  expect(menu).toHaveFocus()

  await userEvent.click(menu)
  await userEvent.click(screen.getByRole('link', { name: 'Services' }))
  expect(menu).toHaveAttribute('aria-expanded', 'false')
})

it('starts from the saved choice', () => {
  localStorage.setItem('theme', 'dark')
  render(<App />)
  expect(document.documentElement).toHaveClass('dark')
})

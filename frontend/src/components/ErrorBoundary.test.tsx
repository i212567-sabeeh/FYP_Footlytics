import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { setAccessToken } from '../features/auth/tokenStorage'
import { AppProviders } from './AppProviders'
import { ErrorBoundary } from './ErrorBoundary'

// A lazily loaded chunk can fail to download (for example after a redeploy).
// The getter rejects the page import with the browser's own error; an error
// thrown by the factory itself would reach the page wrapped by Vitest.
vi.mock('../pages/AnalyticsPage', () => ({
  get AnalyticsPage() { throw new TypeError('Failed to fetch dynamically imported module: http://localhost/assets/AnalyticsPage-1a2b3c.js') },
}))

const fetchMock = vi.fn<typeof fetch>()
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const coach = { id: 1, email: 'coach@example.com', full_name: 'Test Coach', roles: ['coach'], is_active: true, created_at: '', updated_at: '' }
let broken = true
function Unstable() {
  if (broken) throw new Error('Render failed')
  return <p>Recovered content</p>
}

beforeEach(() => {
  broken = true
  // React reports caught render errors on the console; the fallback is what matters here.
  vi.spyOn(console, 'error').mockImplementation(() => undefined)
  fetchMock.mockReset().mockImplementation(async (input) => {
    const path = String(input)
    if (path === '/api/auth/me') return json(coach)
    if (/^\/api\/(clubs|teams|matches)\?/.test(path)) return json({ items: [], total: 0, offset: 0, limit: 25 })
    return json({ detail: 'Not found' }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); setAccessToken(null) })

describe('error boundary', () => {
  it('shows an alert fallback that can try again or reload the page', () => {
    const reload = vi.fn()
    render(<ErrorBoundary onReload={reload}><Unstable /></ErrorBoundary>)
    expect(screen.getByRole('alert')).toHaveTextContent('This page could not be displayed.')
    expect(screen.getByRole('heading', { name: 'Something went wrong' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Reload page' }))
    expect(reload).toHaveBeenCalledTimes(1)
    broken = false
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(screen.getByText('Recovered content')).toBeVisible()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it.each([
    'Failed to fetch dynamically imported module: http://localhost/assets/AnalyticsPage-1a2b3c.js', // Chrome, Edge
    'error loading dynamically imported module: http://localhost/assets/AnalyticsPage-1a2b3c.js', // Firefox
    'Importing a module script failed.', // Safari
    'Unable to preload CSS for http://localhost/assets/AnalyticsPage-1a2b3c.css', // Vite
  ])('offers only a reload when the page code cannot be loaded: %s', (message) => {
    const reload = vi.fn()
    function MissingCode(): never { throw new TypeError(message) }
    render(<ErrorBoundary onReload={reload}><MissingCode /></ErrorBoundary>)
    expect(screen.getByRole('alert')).toHaveTextContent('This page could not be loaded.')
    // A failed lazy import stays failed until the document reloads, so "Try again" could never work.
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Reload page' }))
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it('keeps the app shell when a lazy page fails and resets on navigation', async () => {
    setAccessToken('boundary-token')
    render(<AppProviders><MemoryRouter initialEntries={['/matches/1/analytics']}><App /></MemoryRouter></AppProviders>)
    expect(await screen.findByRole('alert')).toHaveTextContent('This page could not be loaded.')
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Logout' })).toBeVisible()
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Main navigation' })).getByRole('link', { name: /^Matches$/ }))
    expect(await screen.findByRole('heading', { name: 'Matches' })).toBeVisible()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})

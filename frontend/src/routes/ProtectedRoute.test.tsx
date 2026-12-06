import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/client'
import { AuthContext, type AuthState } from '../features/auth/AuthContext'
import type { User } from '../features/auth/types'
import { ProtectedRoute } from './ProtectedRoute'

const user: User = { id: 1, email: 'coach@example.com', full_name: 'Test Coach', roles: ['coach'], is_active: true, created_at: '', updated_at: '' }
const failure = new ApiError(503, 'The server could not complete the request. Please try again.')

function LoginProbe() {
  return <p>{`Sign-in requested from ${JSON.stringify(useLocation().state)}`}</p>
}
function renderRoute(auth: Partial<AuthState>, path = '/matches') {
  const value: AuthState = { user: null, accessToken: 'token', isLoading: false, error: null, login: vi.fn(), logout: vi.fn(), retrySession: vi.fn(), ...auth }
  render(<AuthContext.Provider value={value}><MemoryRouter initialEntries={[path]}><Routes>
    <Route path="login" element={<LoginProbe />} />
    <Route element={<ProtectedRoute />}><Route path="matches" element={<p>Protected matches</p>} /></Route>
  </Routes></MemoryRouter></AuthContext.Provider>)
  return value
}

describe('protected routes', () => {
  it('remembers the requested path and query for sign-in', () => {
    renderRoute({ accessToken: null }, '/matches?club_id=5')
    expect(screen.getByText('Sign-in requested from {"from":"/matches?club_id=5"}')).toBeVisible()
  })

  it('blocks the page when the initial session check fails', () => {
    renderRoute({ error: failure })
    expect(screen.getByRole('heading', { name: 'Unable to verify your session' })).toBeVisible()
    expect(screen.queryByText('Protected matches')).not.toBeInTheDocument()
  })

  it('keeps protected content mounted when a later session check fails', () => {
    const auth = renderRoute({ user, error: failure })
    expect(screen.getByText('Protected matches')).toBeVisible()
    expect(screen.queryByRole('heading', { name: 'Unable to verify your session' })).not.toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Your session could not be re-checked. The server could not complete the request.')
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(auth.retrySession).toHaveBeenCalledTimes(1)
  })
})

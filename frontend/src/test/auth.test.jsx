import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { AuthProvider } from '../context/AuthContext'
import ProtectedRoute from '../components/ProtectedRoute'
import { LanguageProvider } from '../context/LanguageContext'
import { ToastProvider } from '../context/ToastContext'
import LoginPage from '../pages/LoginPage'
import RegisterPage from '../pages/RegisterPage'
import { clearToken, setToken } from '../api/client'

describe('AuthProvider and ProtectedRoute', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
  })

  it('redirects unauthenticated users to /login', async () => {
    render(
      <MemoryRouter initialEntries={['/dashboard']}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<div>Login Page</div>} />
            <Route
              path="/dashboard"
              element={
                <ProtectedRoute>
                  <div>Secret Dashboard</div>
                </ProtectedRoute>
              }
            />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(screen.getByText('Login Page')).toBeInTheDocument()
    })
    expect(screen.queryByText('Secret Dashboard')).not.toBeInTheDocument()
  })

  it('restores authenticated user session and renders protected route', async () => {
    setToken('valid-token')
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ id: 7, email: 'user@example.com', username: 'reader' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    )

    render(
      <MemoryRouter initialEntries={['/dashboard']}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<div>Login Page</div>} />
            <Route
              path="/dashboard"
              element={
                <ProtectedRoute>
                  <div>Secret Dashboard</div>
                </ProtectedRoute>
              }
            />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(screen.getByText('Secret Dashboard')).toBeInTheDocument()
    })
    clearToken()
  })
})

describe('RegisterPage password confirmation', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
  })

  function renderRegister() {
    return render(
      <MemoryRouter initialEntries={['/register']}>
        <LanguageProvider>
          <ToastProvider>
            <AuthProvider>
              <Routes>
                <Route path="/register" element={<RegisterPage />} />
                <Route path="/login" element={<LoginPage />} />
                <Route
                  path="/dashboard"
                  element={
                    <ProtectedRoute>
                      <div>Dashboard Page</div>
                    </ProtectedRoute>
                  }
                />
              </Routes>
            </AuthProvider>
          </ToastProvider>
        </LanguageProvider>
      </MemoryRouter>
    )
  }

  function mockRegisterAutoLoginFetch() {
    return vi.spyOn(globalThis, 'fetch').mockImplementation((url) => {
      if (url === '/api/auth/register') {
        return Promise.resolve(
          new Response(JSON.stringify({ id: 12, username: 'wanderer_01', email: 'w@example.com', created_at: '2026-12-31T00:00:00Z' }), {
            status: 201,
            headers: { 'Content-Type': 'application/json' },
          })
        )
      }
      if (url === '/api/auth/login') {
        return Promise.resolve(
          new Response(JSON.stringify({ access_token: 'new-jwt-token', token_type: 'bearer' }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        )
      }
      if (url === '/api/auth/me') {
        return Promise.resolve(
          new Response(JSON.stringify({ id: 12, username: 'wanderer_01', email: 'w@example.com' }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        )
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`))
    })
  }

  it('uses password confirmation placeholder, auto-authenticates, and redirects directly to /dashboard', async () => {
    const fetchMock = mockRegisterAutoLoginFetch()

    renderRegister()

    const confirmInput = screen.getByLabelText('Confirm Password')
    expect(confirmInput).toHaveAttribute('placeholder', 'Confirm password')
    expect(confirmInput.getAttribute('placeholder')).not.toMatch(/CONFIRM/)

    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'wanderer_01' } })
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'w@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'SecretPass123!' } })
    fireEvent.change(confirmInput, { target: { value: 'SecretPass123!' } })
    fireEvent.submit(confirmInput.closest('form'))

    await waitFor(() => {
      expect(screen.getByText('Dashboard Page')).toBeInTheDocument()
    })
    expect(localStorage.getItem('yugen_access_token')).toBe('new-jwt-token')
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      '/api/auth/register',
      '/api/auth/login',
      '/api/auth/me',
    ])
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/auth/register',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          username: 'wanderer_01',
          email: 'w@example.com',
          password: 'SecretPass123!',
        }),
      })
    )
  })

  it('rejects mismatched or case-different password confirmation without calling API', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch')
    renderRegister()

    const confirmInput = screen.getByLabelText('Confirm Password')
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'wanderer_01' } })
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'w@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'SecretPass123!' } })
    fireEvent.change(confirmInput, { target: { value: 'secretpass123!' } })
    fireEvent.submit(confirmInput.closest('form'))

    await waitFor(() => {
      expect(screen.getByText('Passwords do not match')).toBeInTheDocument()
    })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('prevents duplicate registration requests on rapid double-submit', async () => {
    let resolveRegister
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation((url) => {
      if (url === '/api/auth/register') {
        return new Promise((resolve) => { resolveRegister = resolve })
      }
      if (url === '/api/auth/login') {
        return Promise.resolve(
          new Response(JSON.stringify({ access_token: 'double-submit-token', token_type: 'bearer' }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        )
      }
      if (url === '/api/auth/me') {
        return Promise.resolve(
          new Response(JSON.stringify({ id: 13, username: 'wanderer_02', email: 'w2@example.com' }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        )
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`))
    })

    renderRegister()

    const confirmInput = screen.getByLabelText('Confirm Password')
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'wanderer_02' } })
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'w2@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'SecretPass123!' } })
    fireEvent.change(confirmInput, { target: { value: 'SecretPass123!' } })

    const form = confirmInput.closest('form')
    fireEvent.submit(form)
    fireEvent.submit(form)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    resolveRegister(
      new Response(JSON.stringify({ id: 13, username: 'wanderer_02', email: 'w2@example.com', created_at: '2026-12-31T00:00:00Z' }), {
        status: 201,
        headers: { 'Content-Type': 'application/json' },
      })
    )
    await waitFor(() => {
      expect(screen.getByText('Dashboard Page')).toBeInTheDocument()
    })
  })

  it('redirects already authenticated users from /login to /dashboard', async () => {
    setToken('existing-token')
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ id: 7, email: 'user@example.com', username: 'reader' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    )

    render(
      <MemoryRouter initialEntries={['/login']}>
        <LanguageProvider>
          <ToastProvider>
            <AuthProvider>
              <Routes>
                <Route path="/login" element={<LoginPage />} />
                <Route
                  path="/dashboard"
                  element={
                    <ProtectedRoute>
                      <div>Dashboard Page</div>
                    </ProtectedRoute>
                  }
                />
              </Routes>
            </AuthProvider>
          </ToastProvider>
        </LanguageProvider>
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(screen.getByText('Dashboard Page')).toBeInTheDocument()
    })
    clearToken()
  })
})

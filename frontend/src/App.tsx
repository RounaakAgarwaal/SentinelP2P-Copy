import { useCallback, useEffect, useState } from 'react'

import AppShell from '@/layouts/AppShell'
import LoginPage from '@/pages/LoginPage'
import PlatformAdminPage from '@/pages/PlatformAdminPage'
import {
  getCurrentUser,
  getHealth,
  loginAdmin,
  loginCompany,
  logoutAdmin,
  registerCompany,
  setAuthRole,
  type CompanyRegistration,
} from '@/services/api'
import type { ApiConnectionState, HealthResponse } from '@/types/api'

export default function App() {
  const [apiState, setApiState] = useState<ApiConnectionState>('checking')
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [username, setUsername] = useState<string | null>(null)
  const [role, setRole] = useState<string | null>(null)
  const [authChecking, setAuthChecking] = useState(true)

  const clearSession = useCallback(() => {
    setAuthRole(null)
    setUsername(null)
    setRole(null)
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    getHealth(controller.signal)
      .then((response) => {
        setHealth(response)
        setApiState('connected')
      })
      .catch(() => {
        if (!controller.signal.aborted) setApiState('unavailable')
      })
    getCurrentUser()
      .then((response) => {
        setAuthRole(response.role)
        setUsername(response.username || null)
        setRole(response.role || null)
      })
      .catch(() => {
        setAuthRole(null)
        setUsername(null)
        setRole(null)
      })
      .finally(() => setAuthChecking(false))
    window.addEventListener('sentinel:unauthorized', clearSession)
    return () => {
      controller.abort()
      window.removeEventListener('sentinel:unauthorized', clearSession)
    }
  }, [])

  async function signIn(user: string, password: string) {
    const response = await loginAdmin(user, password)
    setAuthRole(response.role)
    setUsername(response.username || null)
    setRole(response.role || null)
  }

  async function signInCompany(email: string, password: string) {
    const response = await loginCompany(email, password)
    setAuthRole(response.role)
    setUsername(response.username || null)
    setRole(response.role || null)
  }

  async function register(payload: CompanyRegistration) {
    const response = await registerCompany(payload)
    setAuthRole(response.role)
    setUsername(response.username || null)
    setRole(response.role || null)
  }

  async function signOut() {
    try {
      await logoutAdmin()
      setUsername(null)
    } catch {
      // Keep the session visible if the server could not clear its cookie.
    }
  }

  if (authChecking) {
    return <main className="flex min-h-screen items-center justify-center bg-background text-sm text-muted-foreground">Checking administrator session…</main>
  }
  if (!username) return (
    <LoginPage
      onLogin={signIn}
      onCompanyLogin={signInCompany}
      onRegister={register}
    />
  )
  if (role === 'platform_admin') {
    return <PlatformAdminPage username={username} onLogout={signOut} />
  }

  return <AppShell apiState={apiState} apiMessage={health?.message} username={username} onLogout={signOut} />
}

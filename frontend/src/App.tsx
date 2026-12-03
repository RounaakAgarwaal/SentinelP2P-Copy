import { useCallback, useEffect, useState } from 'react'

import AppShell from '@/layouts/AppShell'
import LoginPage from '@/pages/LoginPage'
import { getCurrentUser, getHealth, loginAdmin, logoutAdmin } from '@/services/api'
import type { ApiConnectionState, HealthResponse } from '@/types/api'

export default function App() {
  const [apiState, setApiState] = useState<ApiConnectionState>('checking')
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [username, setUsername] = useState<string | null>(null)
  const [authChecking, setAuthChecking] = useState(true)

  const clearSession = useCallback(() => setUsername(null), [])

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
      .then((response) => setUsername(response.username || null))
      .catch(() => setUsername(null))
      .finally(() => setAuthChecking(false))
    window.addEventListener('sentinel:unauthorized', clearSession)
    return () => {
      controller.abort()
      window.removeEventListener('sentinel:unauthorized', clearSession)
    }
  }, [])

  async function signIn(user: string, password: string) {
    const response = await loginAdmin(user, password)
    setUsername(response.username || null)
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
  if (!username) return <LoginPage onLogin={signIn} />

  return <AppShell apiState={apiState} apiMessage={health?.message} username={username} onLogout={signOut} />
}

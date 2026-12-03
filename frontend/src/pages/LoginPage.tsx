import { useState, type FormEvent } from 'react'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'

type LoginPageProps = {
  onLogin: (username: string, password: string) => Promise<void>
  error?: string
}

export default function LoginPage({ onLogin, error }: LoginPageProps) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setFormError('')
    setSubmitting(true)
    try {
      await onLogin(username, password)
    } catch (caught) {
      setFormError(caught instanceof Error ? caught.message : 'Unable to sign in.')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-background px-4 py-10 text-foreground">
      <div className="w-full max-w-[420px]">
        <div className="mb-6 text-center">
          <div className="mx-auto mb-3 flex size-12 items-center justify-center rounded-xl bg-primary text-lg font-semibold text-primary-foreground">S</div>
          <h1 className="text-xl font-semibold tracking-tight">Sentinel<span className="text-primary">P2P</span></h1>
          <p className="mt-1 text-sm text-muted-foreground">Administrator sign in</p>
        </div>
        <Card className="p-6 sm:p-8">
          <form className="space-y-4" onSubmit={submit}>
            <div className="space-y-1.5">
              <label htmlFor="admin-username" className="text-sm font-medium">Username</label>
              <Input id="admin-username" autoComplete="username" value={username} onChange={(event) => setUsername(event.target.value)} required />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="admin-password" className="text-sm font-medium">Password</label>
              <Input id="admin-password" type="password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} required />
            </div>
            {(formError || error) && <p role="alert" className="rounded-md bg-critical/10 px-3 py-2 text-sm text-[#9b5140]">{formError || error}</p>}
            <Button className="w-full" type="submit" disabled={submitting}>{submitting ? 'Signing in…' : 'Sign in'}</Button>
          </form>
          <p className="mt-5 text-center text-xs leading-relaxed text-muted-foreground">Access is limited to the configured SentinelP2P administrator.</p>
        </Card>
      </div>
    </main>
  )
}

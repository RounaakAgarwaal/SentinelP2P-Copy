
import { useState, type FormEvent } from 'react'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import {
  requestCompanyPasswordReset,
  resetCompanyPassword,
  type CompanyRegistration,
} from '@/services/api'

type LoginPageProps = {
  onLogin: (username: string, password: string) => Promise<void>
  onCompanyLogin: (email: string, password: string) => Promise<void>
  onRegister: (payload: CompanyRegistration) => Promise<void>
  error?: string
}

const features = [
  {
    number: '01',
    title: 'Invoice Intelligence',
    description: 'Identify anomalies and financial risk signals.',
    color: 'text-primary-hover',
  },
  {
    number: '02',
    title: 'Vendor Intelligence',
    description: 'Explore vendors and business relationships.',
    color: 'text-sage',
  },
  {
    number: '03',
    title: 'AI-powered Investigations',
    description: 'Review evidence with intelligent assistance.',
    color: 'text-ai-accent',
  },
]

export default function LoginPage({
  onLogin,
  onCompanyLogin,
  onRegister,
  error,
}: LoginPageProps) {
  const [mode, setMode] = useState<'legacy' | 'company' | 'register' | 'forgot' | 'reset'>(() => (
    new URLSearchParams(window.location.search).has('reset_token') ? 'reset' : 'legacy'
  ))
  const [resetToken] = useState(() => new URLSearchParams(window.location.search).get('reset_token') || '')
  const [username, setUsername] = useState('')
  const [companyName, setCompanyName] = useState('')
  const [administratorName, setAdministratorName] = useState('')
  const [businessEmail, setBusinessEmail] = useState('')
  const [password, setPassword] = useState('')
  const [passwordConfirmation, setPasswordConfirmation] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState('')
  const [notice, setNotice] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()

    if (submitting) return

    setFormError('')
    setSubmitting(true)

    try {
      if (mode === 'register') {
        await onRegister({
          company_name: companyName,
          administrator_name: administratorName,
          business_email: businessEmail,
          password,
          password_confirmation: passwordConfirmation,
        })
      } else if (mode === 'company') {
        await onCompanyLogin(username, password)
      } else if (mode === 'forgot') {
        await requestCompanyPasswordReset(username)
        setNotice('If an active company account matches that email, a password reset link has been sent.')
      } else if (mode === 'reset') {
        await resetCompanyPassword(resetToken, password, passwordConfirmation)
        setNotice('Password updated. You can now sign in with your new password.')
        setPassword('')
        setPasswordConfirmation('')
        setMode('company')
        window.history.replaceState({}, '', window.location.pathname)
      } else {
        await onLogin(username, password)
      }
      setFormError('')
    } catch (caught) {
      setFormError(
        caught instanceof Error
          ? caught.message
          : 'Unable to sign in.',
      )
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <main className="relative min-h-screen overflow-hidden bg-background text-foreground">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{
          background:
            'radial-gradient(ellipse at 15% 20%, #3b82f615, transparent 45%), radial-gradient(ellipse at 85% 80%, #22d3ee08, transparent 40%)',
        }}
      />

      <div className="relative mx-auto grid min-h-screen max-w-[1600px] lg:grid-cols-2">

        {/* Left branding panel */}
        <section className="hidden flex-col justify-between border-r border-border bg-sidebar/60 p-12 lg:flex xl:p-16">

          <div className="flex items-center gap-3">
            <div className="flex size-12 items-center justify-center rounded-xl bg-primary text-xl font-bold text-primary-foreground">
              S
            </div>

            <div>
              <h1 className="text-xl font-bold tracking-tight">
                Sentinel
                <span className="text-primary-hover">P2P</span>
              </h1>

              <p className="text-xs text-muted-foreground">
                Financial Intelligence Platform
              </p>
            </div>
          </div>

          <div className="my-12 max-w-xl">

            <div className="mb-6 inline-flex items-center gap-2 rounded-full border border-ai-accent/20 bg-ai-accent/10 px-3 py-1.5 text-xs font-medium text-ai-accent">
              <span className="size-2 rounded-full bg-ai-accent" />
              Intelligent Procurement Analytics
            </div>

            <h2 className="text-4xl font-bold leading-tight tracking-tight xl:text-5xl">
              Intelligence beyond
              <span className="block bg-gradient-to-r from-primary-hover to-ai-accent bg-clip-text text-transparent">
                transactions.
              </span>
            </h2>

            <p className="mt-5 max-w-lg text-base leading-7 text-muted-foreground">
              Detect financial anomalies, uncover vendor relationships,
              and investigate procurement risks through a unified
              intelligence workspace.
            </p>

            {/* Decorative network visualization */}
            <div className="relative mt-8 overflow-hidden rounded-2xl border border-border bg-background/60 p-4">

              <svg
                viewBox="0 0 440 190"
                className="h-auto w-full"
                aria-hidden="true"
              >
                <defs>
                  <pattern
                    id="login-grid"
                    width="20"
                    height="20"
                    patternUnits="userSpaceOnUse"
                  >
                    <circle
                      cx="1"
                      cy="1"
                      r="0.8"
                      fill="#26364d"
                    />
                  </pattern>
                </defs>

                <rect
                  width="440"
                  height="190"
                  fill="url(#login-grid)"
                />

                <g stroke="#40536d" strokeWidth="1.5">
                  <path d="M220 95 L70 40" />
                  <path d="M220 95 L70 150" />
                  <path d="M220 95 L370 40" />
                  <path d="M220 95 L370 150" />
                  <path d="M220 95 L150 20" />
                  <path d="M220 95 L290 170" />
                  <path
                    d="M70 40 L70 150"
                    strokeDasharray="5 5"
                  />
                  <path
                    d="M370 40 L370 150"
                    strokeDasharray="5 5"
                  />
                </g>

                <circle cx="220" cy="95" r="44" fill="#3b82f6" opacity="0.06" />
                <circle cx="220" cy="95" r="32" fill="#3b82f6" opacity="0.12" />
                <circle cx="220" cy="95" r="20" fill="#3b82f6" />

                <circle cx="70" cy="40" r="9" fill="#34d399" />
                <circle cx="70" cy="150" r="9" fill="#fbbf24" />
                <circle cx="370" cy="40" r="9" fill="#22d3ee" />
                <circle cx="370" cy="150" r="9" fill="#a78bfa" />
                <circle cx="150" cy="20" r="7" fill="#60a5fa" />
                <circle cx="290" cy="170" r="7" fill="#34d399" />

                <text
                  x="220"
                  y="101"
                  textAnchor="middle"
                  fill="#080f1e"
                  fontSize="17"
                  fontWeight="bold"
                >
                  S
                </text>
              </svg>

              <p className="text-center text-[10px] uppercase tracking-widest text-muted-foreground">
                Connected Financial Intelligence
              </p>
            </div>

            {/* Platform features */}
            <div className="mt-8 space-y-4">
              {features.map((feature) => (
                <div
                  key={feature.number}
                  className="flex items-center gap-4"
                >
                  <div
                    className={`flex size-10 shrink-0 items-center justify-center rounded-lg border border-border bg-surface text-xs font-bold ${feature.color}`}
                  >
                    {feature.number}
                  </div>

                  <div>
                    <p className="text-sm font-semibold">
                      {feature.title}
                    </p>

                    <p className="mt-0.5 text-xs text-muted-foreground">
                      {feature.description}
                    </p>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <p className="text-xs text-muted-foreground">
            SentinelP2P · Procurement and Financial Intelligence
          </p>
        </section>

        {/* Right authentication panel */}
        <section className="flex min-h-screen items-center justify-center px-5 py-12 sm:px-10">

          <div className="w-full max-w-[440px]">

            {/* Mobile branding */}
            <div className="mb-8 text-center lg:hidden">
              <div className="mx-auto mb-3 flex size-14 items-center justify-center rounded-2xl bg-primary text-2xl font-bold text-primary-foreground">
                S
              </div>

              <h1 className="text-2xl font-bold">
                Sentinel
                <span className="text-primary-hover">P2P</span>
              </h1>

              <p className="mt-1 text-sm text-muted-foreground">
                Financial Intelligence Platform
              </p>
            </div>

            <div className="mb-7">
              <p className="mb-2 text-xs font-semibold uppercase tracking-widest text-ai-accent">
                {mode === 'register' ? 'Company onboarding' : 'Workspace access'}
              </p>

              <h2 className="text-3xl font-bold tracking-tight">
                {mode === 'register' ? 'Create your company' : 'Welcome back'}
              </h2>

              <p className="mt-2 text-sm leading-6 text-muted-foreground">
                {mode === 'register'
                  ? 'Register an isolated workspace for your organization.'
                  : 'Enter your credentials to access SentinelP2P.'}
              </p>
            </div>

            <Card className="rounded-2xl border border-border bg-surface p-6 shadow-xl sm:p-8">

              <form className="space-y-5" onSubmit={submit}>
                {!['forgot', 'reset'].includes(mode) && <div className="grid grid-cols-3 gap-1 rounded-lg bg-background p-1">
                  {([
                    ['legacy', 'Administrator'],
                    ['company', 'Company'],
                    ['register', 'Register'],
                  ] as const).map(([value, label]) => (
                    <button
                      key={value}
                      type="button"
                      onClick={() => {
                        setMode(value)
                        setFormError('')
                        setNotice('')
                      }}
                      className={`rounded-md px-2 py-2 text-xs font-medium transition-colors ${
                        mode === value
                          ? 'bg-primary text-primary-foreground'
                          : 'text-muted-foreground hover:text-foreground'
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>}

                {mode === 'forgot' && (
                  <div className="space-y-2">
                    <label htmlFor="reset-email" className="text-sm font-medium">Business email</label>
                    <Input id="reset-email" type="email" autoComplete="email" placeholder="you@company.com" value={username} onChange={(event) => setUsername(event.target.value)} disabled={submitting} className="h-12 bg-background" required />
                  </div>
                )}

                {mode === 'reset' && (
                  <p className="text-sm text-muted-foreground">
                    Choose a new password with at least 12 characters.
                  </p>
                )}

                {mode === 'register' && (
                  <>
                    <div className="space-y-2">
                      <label htmlFor="company-name" className="text-sm font-medium">Company name</label>
                      <Input id="company-name" value={companyName} onChange={(event) => setCompanyName(event.target.value)} disabled={submitting} className="h-12 bg-background" required />
                    </div>
                    <div className="space-y-2">
                      <label htmlFor="administrator-name" className="text-sm font-medium">Administrator name</label>
                      <Input id="administrator-name" value={administratorName} onChange={(event) => setAdministratorName(event.target.value)} disabled={submitting} className="h-12 bg-background" required />
                    </div>
                    <div className="space-y-2">
                      <label htmlFor="register-email" className="text-sm font-medium">Business email</label>
                      <Input id="register-email" type="email" value={businessEmail} onChange={(event) => setBusinessEmail(event.target.value)} disabled={submitting} className="h-12 bg-background" required />
                    </div>
                  </>
                )}

                {notice && (
                  <div role="status" className="rounded-lg border border-sage/25 bg-sage/10 px-4 py-3 text-sm leading-5 text-sage">
                    {notice}
                  </div>
                )}

                {['legacy', 'company', 'register', 'reset'].includes(mode) && <div className="space-y-2">
                  <label
                    htmlFor="admin-username"
                    className="text-sm font-medium"
                  >
                    {mode === 'company' ? 'Business email' : mode === 'register' ? 'Password' : mode === 'reset' ? 'New password' : 'Username'}
                  </label>

                  {mode === 'register' || mode === 'reset' ? (
                    <Input
                      id="admin-username"
                      type={showPassword ? 'text' : 'password'}
                      autoComplete="new-password"
                      placeholder="At least 12 characters"
                      value={password}
                      onChange={(event) => setPassword(event.target.value)}
                      disabled={submitting}
                      className="h-12 bg-background"
                      minLength={12}
                      required
                    />
                  ) : (
                    <Input
                      id="admin-username"
                      type={mode === 'company' ? 'email' : 'text'}
                      autoComplete={mode === 'company' ? 'email' : 'username'}
                      placeholder={mode === 'company' ? 'you@company.com' : 'Enter your username'}
                      value={username}
                      onChange={(event) => setUsername(event.target.value)}
                      disabled={submitting}
                      className="h-12 bg-background"
                      required
                    />
                  )}
                </div>}

                {['legacy', 'company'].includes(mode) && <div className="space-y-2">
                  <label
                    htmlFor="admin-password"
                    className="text-sm font-medium"
                  >
                    Password
                  </label>

                  <div className="relative">
                    <Input
                      id="admin-password"
                      type={showPassword ? 'text' : 'password'}
                      autoComplete="current-password"
                      placeholder="Enter your password"
                      value={password}
                      onChange={(event) =>
                        setPassword(event.target.value)
                      }
                      disabled={submitting}
                      className="h-12 bg-background pr-16"
                      required
                    />

                    <button
                      type="button"
                      onClick={() =>
                        setShowPassword((current) => !current)
                      }
                      aria-label={
                        showPassword
                          ? 'Hide password'
                          : 'Show password'
                      }
                      className="absolute right-3 top-1/2 -translate-y-1/2 rounded px-1 py-1 text-xs font-medium text-muted-foreground transition-colors hover:text-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    >
                      {showPassword ? 'Hide' : 'Show'}
                    </button>
                  </div>
                </div>}

                {mode === 'reset' && (
                  <div className="space-y-2">
                    <label htmlFor="password-confirmation" className="text-sm font-medium">Confirm new password</label>
                    <Input id="password-confirmation" type={showPassword ? 'text' : 'password'} autoComplete="new-password" placeholder="Repeat your new password" value={passwordConfirmation} onChange={(event) => setPasswordConfirmation(event.target.value)} disabled={submitting} className="h-12 bg-background" minLength={12} required />
                  </div>
                )}

                {mode === 'register' && (
                  <div className="space-y-2">
                    <label htmlFor="password-confirmation" className="text-sm font-medium">Confirm password</label>
                    <Input
                      id="password-confirmation"
                      type={showPassword ? 'text' : 'password'}
                      autoComplete="new-password"
                      placeholder="Repeat your password"
                      value={passwordConfirmation}
                      onChange={(event) => setPasswordConfirmation(event.target.value)}
                      disabled={submitting}
                      className="h-12 bg-background"
                      minLength={12}
                      required
                    />
                  </div>
                )}

                {mode === 'company' && (
                  <div className="-mt-2 text-right">
                    <button
                      type="button"
                      className="text-sm font-medium text-primary-hover hover:underline"
                      onClick={() => {
                        setMode('forgot')
                        setFormError('')
                        setNotice('')
                      }}
                    >
                      Forgot password?
                    </button>
                  </div>
                )}

                {(formError || error) && (
                  <div
                    role="alert"
                    className="rounded-lg border border-critical/25 bg-critical/10 px-4 py-3 text-sm leading-5 text-critical"
                  >
                    {formError || error}
                  </div>
                )}

                <Button
                  className="h-12 w-full rounded-lg text-sm font-semibold transition-all"
                  type="submit"
                  disabled={submitting}
                >
                  {submitting ? (
                    <span className="flex items-center justify-center gap-2">
                      <span
                        aria-hidden="true"
                        className="size-4 animate-spin rounded-full border-2 border-current border-r-transparent"
                      />
                      {mode === 'register' ? 'Creating workspace...' : mode === 'forgot' ? 'Sending reset link...' : mode === 'reset' ? 'Updating password...' : 'Signing in...'}
                    </span>
                  ) : (
                    mode === 'register' ? 'Create company workspace' : mode === 'forgot' ? 'Send reset link' : mode === 'reset' ? 'Update password' : 'Sign in'
                  )}
                </Button>

                {(mode === 'forgot' || mode === 'reset') && (
                  <button
                    type="button"
                    className="w-full text-sm font-medium text-primary-hover hover:underline"
                    onClick={() => {
                      setMode('company')
                      setFormError('')
                      setNotice('')
                      if (mode === 'reset') window.history.replaceState({}, '', window.location.pathname)
                    }}
                  >
                    Back to company sign in
                  </button>
                )}

              </form>

              <div className="mt-6 border-t border-border pt-5">
                <div className="flex items-center justify-center gap-2">
                  <span className="size-2 rounded-full bg-sage" />

                  <p className="text-xs font-medium text-muted-foreground">
                    Restricted administrator access
                  </p>
                </div>

                <p className="mt-2 text-center text-xs leading-5 text-muted-foreground">
                  Access is limited to the configured
                  SentinelP2P administrator.
                </p>
              </div>

            </Card>

            <p className="mt-6 text-center text-xs leading-5 text-muted-foreground">
              Financial intelligence. Evidence-driven investigations.
            </p>

          </div>
        </section>
      </div>
    </main>
  )
}

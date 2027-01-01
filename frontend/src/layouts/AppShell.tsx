import { lazy, Suspense, useEffect, useState } from 'react'

import { Icon, type IconName } from '@/components/icons'
import { Button } from '@/components/ui/button'
import { SearchInput } from '@/components/ui/search-input'
import type { ApiConnectionState } from '@/types/api'
import { cn } from '@/utils/cn'
import { LoadingState } from '@/components/ui/loading-state'

const DashboardPage = lazy(() => import('@/pages/DashboardPage'))
const InvoiceIntelligencePage = lazy(() => import('@/pages/InvoiceIntelligencePage'))
const VendorIntelligencePage = lazy(() => import('@/pages/VendorIntelligencePage'))
const VendorNetworkPage = lazy(() => import('@/pages/VendorNetworkPage'))
const SentinelAIPage = lazy(() => import('@/pages/SentinelAIPage'))
const PolicyManagementPage = lazy(() => import('@/pages/PolicyManagementPage'))
const DataManagementPage = lazy(() => import('@/pages/DataManagementPage'))
const PlaceholderPage = lazy(() => import('@/pages/PlaceholderPage'))

const navigation: { label: string; page: string; icon: IconName }[] = [
  { label: 'Dashboard', page: 'Dashboard', icon: 'dashboard' },
  { label: 'Invoices', page: 'Invoice Intelligence', icon: 'invoice' },
  { label: 'Vendors', page: 'Vendor Intelligence', icon: 'vendor' },
  { label: 'Network', page: 'Vendor Network', icon: 'network' },
  { label: 'AI Assistant', page: 'Sentinel AI', icon: 'sparkles' },
  { label: 'Policies', page: 'Policy Management', icon: 'settings' },
  { label: 'Data', page: 'Data Management', icon: 'invoice' },
]

type AppShellProps = {
  apiState: ApiConnectionState
  apiMessage?: string
  username: string
  onLogout: () => Promise<void>
}

export default function AppShell({
  apiState,
  apiMessage,
  username,
  onLogout,
}: AppShellProps) {
  const [activePage, setActivePage] = useState('Dashboard')
  const [collapsed, setCollapsed] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)

  useEffect(() => {
    if (!mobileOpen) return
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMobileOpen(false)
    }
    const desktop = window.matchMedia('(min-width: 1024px)')
    const closeOnDesktop = () => {
      if (desktop.matches) setMobileOpen(false)
    }
    window.addEventListener('keydown', closeOnEscape)
    desktop.addEventListener('change', closeOnDesktop)
    closeOnDesktop()
    return () => {
      document.body.style.overflow = previousOverflow
      window.removeEventListener('keydown', closeOnEscape)
      desktop.removeEventListener('change', closeOnDesktop)
    }
  }, [mobileOpen])

  const pageTitle =
    navigation.find((item) => item.page === activePage)?.label ??
    activePage

  const apiLabel =
    apiState === 'connected'
      ? 'API connected'
      : apiState === 'checking'
        ? 'Checking API'
        : 'API unavailable'

  function navigate(page: string) {
    setActivePage(page)
    setMobileOpen(false)
  }

  return (
    <div className="min-h-screen bg-background text-foreground">
      {mobileOpen && (
        <button
          aria-label="Close navigation"
          className="fixed inset-0 z-30 bg-black/65 backdrop-blur-sm lg:hidden"
          onClick={() => setMobileOpen(false)}
        />
      )}

      {/* Sidebar */}
      <aside
        id="workspace-navigation"
        className={cn(
          'fixed inset-y-0 left-0 z-40 flex flex-col border-r border-border bg-surface transition-[width,transform] duration-200 lg:translate-x-0',
          collapsed ? 'w-[76px]' : 'w-[256px]',
          mobileOpen
            ? 'translate-x-0'
            : '-translate-x-full lg:translate-x-0',
          'max-lg:!w-[min(280px,85vw)]',
          !mobileOpen && 'max-lg:invisible',
        )}
      >
        {/* Brand */}
        <div
          className={cn(
            'flex h-[76px] shrink-0 items-center border-b border-border px-5',
            collapsed && 'lg:justify-center lg:px-0 lg:relative',
          )}
        >
          <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground">
            <Icon name="network" size={20} />
          </div>

          <div
            className={cn(
              'ml-3 min-w-0',
              collapsed && 'lg:hidden',
            )}
          >
            <div className="text-[15px] font-semibold tracking-[-0.03em]">
              Sentinel<span className="text-primary">P2P</span>
            </div>

            <div className="text-[10px] font-medium uppercase tracking-[0.12em] text-muted-foreground">
              Financial intelligence
            </div>
          </div>

          <Button
            variant="ghost"
            size="icon"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            aria-expanded={!collapsed}
            className={cn("ml-auto hidden size-8 text-muted-foreground lg:inline-flex", collapsed && "lg:absolute lg:-right-3 lg:top-[58px] lg:z-10 lg:rounded-full lg:border lg:border-border lg:bg-surface")}
            onClick={() => setCollapsed((value) => !value)}
          >
            <Icon name="panel" size={17} />
          </Button>
        </div>

        <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3 lg:hidden">
          <span className="text-xs text-muted-foreground">Workspace navigation</span>
          <button type="button" onClick={() => setMobileOpen(false)} className="rounded-md px-3 py-2 text-xs text-foreground hover:bg-surface-hover">Close</button>
        </div>

        {/* Navigation */}
        <nav
          className="flex-1 space-y-1 overflow-y-auto px-3 py-5"
          aria-label="Main navigation"
        >
          <p
            className={cn(
              'mb-3 px-3 text-[10px] font-semibold uppercase tracking-[0.15em] text-muted-foreground/80',
              collapsed && 'lg:hidden',
            )}
          >
            Workspace
          </p>

          {navigation.map((item) => {
            const active = activePage === item.page

            return (
              <button
                key={item.page}
                type="button"
                onClick={() => navigate(item.page)}
                aria-current={active ? 'page' : undefined}
                title={collapsed ? item.label : undefined}
                className={cn(
                  'group flex h-11 w-full items-center gap-3 rounded-md px-3 text-left text-[13px] font-medium transition-colors',
                  active
                    ? 'bg-primary/10 text-primary'
                    : 'text-muted-foreground hover:bg-background hover:text-foreground',
                  collapsed && 'lg:justify-center lg:px-0',
                )}
              >
                <Icon
                  name={item.icon}
                  size={18}
                  className={cn(
                    'shrink-0',
                    active
                      ? 'text-primary'
                      : 'text-muted-foreground group-hover:text-foreground',
                  )}
                />

                <span
                  className={cn(
                    'truncate',
                    collapsed && 'lg:hidden',
                  )}
                >
                  {item.label}
                </span>
              </button>
            )
          })}
        </nav>

        {/* Administrator Profile */}
        <div
          className={cn(
            'border-t border-border p-4',
            collapsed && 'lg:px-2',
          )}
        >
          <div
            className={cn(
              'flex items-center gap-2.5 rounded-md bg-background p-2.5',
              collapsed &&
                'lg:justify-center lg:bg-transparent lg:p-0',
            )}
          >
            <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary/15 text-xs font-semibold text-primary">
              {username.trim().charAt(0).toUpperCase() || "U"}
            </span>

            <div
              className={cn(
                'min-w-0',
                collapsed && 'lg:hidden',
              )}
            >
              <p className="truncate text-xs font-medium">
                {username}
              </p>

              <p className="truncate text-[11px] text-muted-foreground">
                Administrator
              </p>
            </div>
          </div>
        </div>
      </aside>

      {/* Main Application Area */}
      <div
        className={cn(
          'min-h-screen min-w-0 transition-[margin] duration-200',
          collapsed ? 'lg:ml-[76px]' : 'lg:ml-[256px]',
        )}
      >
        {/* Header */}
        <header className="sticky top-0 z-20 flex h-16 items-center gap-2 sm:h-[76px] sm:gap-3 border-b border-border bg-background/95 px-4 backdrop-blur-sm sm:px-6 lg:px-8">
          <Button
            variant="ghost"
            size="icon"
            className="shrink-0 lg:hidden"
            aria-label="Open navigation"
            aria-expanded={mobileOpen}
            aria-controls="workspace-navigation"
            onClick={() => setMobileOpen(true)}
          >
            <Icon name="menu" />
          </Button>

          {/* Breadcrumb */}
          <div className="min-w-0 flex-1">
            <div className="hidden items-center gap-2 text-[11px] text-muted-foreground sm:flex">
              <span>SentinelP2P</span>
              <Icon name="chevron-right" size={13} />
              <span>{pageTitle}</span>
            </div>

            <h1 className="truncate text-sm font-semibold sm:mt-1">
              {pageTitle}
            </h1>
          </div>

          {/* Global Search */}
          <div className="hidden min-w-0 flex-1 max-w-[340px] md:block">
            <SearchInput
              aria-label="Search"
              placeholder="Search invoices, vendors, evidence..."
              className="h-9 bg-surface text-xs"
            />
          </div>

          {/* API Connection Status */}
          <span
            className="inline-flex shrink-0 items-center gap-2 rounded-full border border-border bg-surface px-2.5 py-1.5 text-[11px] text-muted-foreground "
            title={apiMessage || apiLabel}
          >
            <i
              className={cn(
                'size-1.5 rounded-full',
                apiState === 'connected'
                  ? 'bg-sage'
                  : apiState === 'checking'
                    ? 'bg-warning'
                    : 'bg-critical',
              )}
            />

            <span className="hidden xl:inline">{apiLabel}</span>
            <span className="sr-only xl:hidden">{apiLabel}</span>
          </span>

          {/* Notifications */}
          <Button
            variant="ghost"
            size="icon"
            aria-label="Notifications (placeholder)"
            title="Notifications are not configured"
            className="relative hidden shrink-0 text-muted-foreground sm:inline-flex"
          >
            <Icon name="bell" size={18} />
          </Button>

          {/* Current User */}
          <span
            className="hidden max-w-28 truncate text-xs font-medium text-muted-foreground sm:block"
            title={username}
          >
            {username}
          </span>

          {/* Logout */}
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void onLogout()}
            className="shrink-0 text-xs text-muted-foreground"
          >
            Sign out
          </Button>
        </header>

        {/* Page Content */}
        <main className="mx-auto w-full min-w-0 max-w-[1440px] px-3 py-4 sm:px-6 sm:py-8 lg:px-8">
          <Suspense fallback={<LoadingState label="Loading workspace..." />}>
            {activePage === 'Dashboard' ? (
              <DashboardPage onNavigate={navigate} />
            ) : activePage === 'Invoice Intelligence' ? (
              <InvoiceIntelligencePage />
            ) : activePage === 'Vendor Intelligence' ? (
              <VendorIntelligencePage />
            ) : activePage === 'Vendor Network' ? (
              <VendorNetworkPage />
            ) : activePage === 'Sentinel AI' ? (
              <SentinelAIPage apiState={apiState} />
            ) : activePage === 'Policy Management' ? (
              <PolicyManagementPage />
            ) : activePage === 'Data Management' ? (
              <DataManagementPage />
            ) : (
              <PlaceholderPage title={activePage} />
            )}
          </Suspense>
        </main>
      </div>
    </div>
  )
}
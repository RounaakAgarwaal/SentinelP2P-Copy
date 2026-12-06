import { useCallback, useEffect, useState } from 'react'

import { Icon } from '@/components/icons'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { EmptyState } from '@/components/ui/empty-state'
import { LoadingState } from '@/components/ui/loading-state'
import { PageHeader } from '@/components/ui/page-header'
import { StatusBadge } from '@/components/ui/status-badge'
import { getDashboardActivity, getDashboardSummary, getRecentInvoices } from '@/services/api'
import type { DashboardActivity, DashboardSummary, RecentInvoices } from '@/types/api'

type Result<T> = { data: T | null; error: string | null }
type DashboardData = {
  summary: Result<DashboardSummary>
  invoices: Result<RecentInvoices>
  activity: Result<DashboardActivity>
}

const initial: DashboardData = {
  summary: { data: null, error: null },
  invoices: { data: null, error: null },
  activity: { data: null, error: null },
}

function number(value: number | null | undefined) {
  if (value == null) return 'Unavailable'
  return new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 }).format(value)
}

function date(value: string | null | undefined) {
  if (!value) return '—'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
}

function DataError({ label }: { label: string }) {
  return <EmptyState title={`${label} unavailable`} description="The API could not load this section. Check the backend connection, then refresh." />
}

export default function DashboardPage({ onNavigate }: { onNavigate: (page: string) => void }) {
  const [data, setData] = useState<DashboardData>(initial)
  const [loading, setLoading] = useState(true)
  const [refreshedAt, setRefreshedAt] = useState<Date | null>(null)

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true)
    const calls = await Promise.allSettled([
      getDashboardSummary(signal),
      getRecentInvoices(signal),
      getDashboardActivity(signal),
    ])
    if (signal?.aborted) return
    const keys: (keyof DashboardData)[] = ['summary', 'invoices', 'activity']
    const next: DashboardData = { ...initial }
    calls.forEach((call, index) => {
      const key = keys[index]
      if (call.status === 'fulfilled') {
        ;(next[key] as { data: unknown; error: string | null }) = { data: call.value, error: null }
      } else {
        ;(next[key] as { data: unknown; error: string | null }) = {
          data: null,
          error: call.reason instanceof Error ? call.reason.message : 'Request failed',
        }
      }
    })
    setData(next)
    setRefreshedAt(new Date())
    setLoading(false)
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  const metrics = data.summary.data?.metrics
  const metricCards = [
    { label: 'Invoices', key: 'total_invoices' as const, tone: 'text-foreground' },
    { label: 'Flagged for review', key: 'flagged_invoices' as const, tone: 'text-[#9d5c49]' },
    { label: 'Vendors', key: 'total_vendors' as const, tone: 'text-[#536b58]' },
  ]

  return (
    <div className="space-y-5 sm:space-y-6">
      <PageHeader
        title="Dashboard"
        description="A concise view of current invoice, vendor, and investigation data."
        actions={<Button variant="secondary" onClick={() => void load()} disabled={loading}>
          <Icon name="panel" size={16} /> {loading ? 'Refreshing…' : 'Refresh'}
        </Button>}
      />

      {loading && !data.summary.data && <LoadingState label="Loading dashboard…" />}
      {data.summary.error && !data.summary.data && <DataError label="Dashboard summary" />}

      <div className="grid gap-3 sm:grid-cols-3">
        {metricCards.map((item) => {
          const metric = metrics?.[item.key]
          return <Card key={item.key}>
            <CardContent className="p-4 sm:p-5">
              <p className="text-xs font-medium text-muted-foreground">{item.label}</p>
              <p className={`mt-2 text-2xl font-semibold tracking-tight ${item.tone}`}>{number(metric?.value)}</p>
              {!metric?.available && metric?.reason && <p className="mt-1 text-xs text-muted-foreground">{metric.reason}</p>}
            </CardContent>
          </Card>
        })}
      </div>

      <Card>
        <CardHeader className="pb-3"><CardTitle>Quick actions</CardTitle></CardHeader>
        <CardContent className="flex flex-col gap-3 pt-0 sm:flex-row">
          <Button onClick={() => onNavigate('Invoice Intelligence')} className="justify-start sm:justify-center">
            <Icon name="invoice" size={16} /> Investigate Invoice
          </Button>
          <Button variant="secondary" onClick={() => onNavigate('Vendor Intelligence')} className="justify-start sm:justify-center">
            <Icon name="vendor" size={16} /> Investigate Vendor
          </Button>
        </CardContent>
      </Card>

      <div className="grid gap-5 xl:grid-cols-2">
        <Card>
          <CardHeader className="flex-row items-center justify-between gap-3">
            <div><CardTitle>Recent investigations</CardTitle><p className="mt-1 text-xs text-muted-foreground">Latest records from the current MongoDB-backed API</p></div>
            <StatusBadge tone={data.activity.data?.investigations_available ? 'sage' : 'neutral'}>
              {data.activity.data?.investigations_available ? 'Available' : 'Unavailable'}
            </StatusBadge>
          </CardHeader>
          <CardContent className="pt-0">
            {data.activity.error ? <DataError label="Investigation records" /> : !data.activity.data ? <LoadingState label="Loading investigations…" /> : !data.activity.data.investigations_available ?
              <EmptyState title="Investigation data unavailable" description={data.activity.data.investigations_reason ?? data.activity.data.note} /> :
              data.activity.data.investigations.length === 0 ?
                <EmptyState title="No investigation records returned" description="No records were provided by the current investigation source." /> :
                <div className="divide-y divide-border rounded-md border border-border">
                  {data.activity.data.investigations.slice(0, 5).map((item) => <div key={item.investigation_id} className="flex items-center justify-between gap-3 p-3">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium">{item.vendor_name ?? item.vendor_id}</p>
                      <p className="truncate text-xs text-muted-foreground">{item.investigation_id}{item.invoice_id ? ` · ${item.invoice_id}` : ''} · {date(item.created_at)}</p>
                    </div>
                    <StatusBadge>{item.status}</StatusBadge>
                  </div>)}
                </div>}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex-row items-center justify-between gap-3">
            <div><CardTitle>Flagged invoices</CardTitle><p className="mt-1 text-xs text-muted-foreground">Automated review signals for human auditors</p></div>
            <StatusBadge tone="warning">Review signals</StatusBadge>
          </CardHeader>
          <CardContent className="pt-0">
            {data.invoices.error ? <DataError label="Flagged invoices" /> : !data.invoices.data ? <LoadingState label="Loading flagged invoices…" /> : !data.invoices.data.available || data.invoices.data.items.length === 0 ?
              <EmptyState title="No flagged invoice rows available" description={data.invoices.data.note} /> :
              <div className="divide-y divide-border rounded-md border border-border">
                {data.invoices.data.items.slice(0, 5).map((invoice) => <button key={invoice.invoice_id} type="button" onClick={() => onNavigate('Invoice Intelligence')} className="flex w-full items-start justify-between gap-3 p-3 text-left hover:bg-background">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-primary">{invoice.invoice_id}</p>
                    <p className="truncate text-xs text-muted-foreground">{invoice.vendor_name ?? invoice.vendor_id ?? 'Vendor unavailable'} · {date(invoice.invoice_date)}</p>
                    <div className="mt-2 flex flex-wrap gap-1">
                      {invoice.detection_sources.length ? invoice.detection_sources.map((source) => <StatusBadge key={source} tone="warning">{source}</StatusBadge>) : <span className="text-xs text-muted-foreground">Signal details unavailable</span>}
                    </div>
                  </div>
                  <span className="shrink-0 text-sm font-medium tabular-nums">{number(invoice.amount)}</span>
                </button>)}
              </div>}
          </CardContent>
        </Card>
      </div>

      <div className="flex flex-col justify-between gap-2 border-t border-border pt-4 text-[11px] text-muted-foreground sm:flex-row">
        <p>Automated flags are review signals, not confirmed fraud. Human auditors make final decisions.</p>
        <p>{refreshedAt ? `Updated ${refreshedAt.toLocaleTimeString()}` : ''}</p>
      </div>
    </div>
  )
}

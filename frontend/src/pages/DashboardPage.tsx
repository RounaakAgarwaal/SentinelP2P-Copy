import { useCallback, useEffect, useState } from 'react'
import { PieChart, Pie, Cell, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts'

import { Icon } from '@/components/icons'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { EmptyState } from '@/components/ui/empty-state'
import { LoadingState } from '@/components/ui/loading-state'
import { PageHeader } from '@/components/ui/page-header'
import { StatusBadge } from '@/components/ui/status-badge'
import {
  getDashboardActivity,
  getDashboardSummary,
  getRecentInvoices,
} from '@/services/api'
import type {
  DashboardActivity,
  DashboardSummary,
  RecentInvoices,
} from '@/types/api'

type Result<T> = {
  data: T | null
  error: string | null
}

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

  return new Intl.NumberFormat('en-IN', {
    maximumFractionDigits: 2,
  }).format(value)
}

function date(value: string | null | undefined) {
  if (!value) return '—'

  const parsed = new Date(value)

  return Number.isNaN(parsed.getTime())
    ? value
    : parsed.toLocaleDateString('en-IN', {
        day: '2-digit',
        month: 'short',
        year: 'numeric',
      })
}

function DataError({ label }: { label: string }) {
  return (
    <EmptyState
      title={`${label} unavailable`}
      description="The API could not load this section. Check the backend connection, then refresh."
    />
  )
}

export default function DashboardPage({
  onNavigate,
}: {
  onNavigate: (page: string) => void
}) {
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

    const keys: (keyof DashboardData)[] = [
      'summary',
      'invoices',
      'activity',
    ]

    const next: DashboardData = { ...initial }

    calls.forEach((call, index) => {
      const key = keys[index]

      if (call.status === 'fulfilled') {
        ;(next[key] as {
          data: unknown
          error: string | null
        }) = {
          data: call.value,
          error: null,
        }
      } else {
        ;(next[key] as {
          data: unknown
          error: string | null
        }) = {
          data: null,
          error:
            call.reason instanceof Error
              ? call.reason.message
              : 'Request failed',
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

  const total = metrics?.total_invoices?.available ? metrics.total_invoices.value : null
  const flagged = metrics?.flagged_invoices?.available ? metrics.flagged_invoices.value : null
  const validCounts = typeof total === 'number' && typeof flagged === 'number' && Number.isFinite(total) && Number.isFinite(flagged) && total >= flagged && flagged >= 0
  const flagRate = validCounts && Number(total) > 0 ? (Number(flagged) / Number(total) * 100).toFixed(2) : null
  const distribution = validCounts ? [
    { name: 'Flagged', value: Number(flagged), color: '#f87171' },
    { name: 'Not flagged', value: Number(total) - Number(flagged), color: '#34d399' },
  ] : []
  const recent = data.invoices.data?.available ? data.invoices.data.items : []
  const signalCounts = new Map<string, number>()
  recent.forEach(invoice => new Set(invoice.detection_sources).forEach(source => {
    signalCounts.set(source, (signalCounts.get(source) ?? 0) + 1)
  }))
  const signals = Array.from(signalCounts, ([name, count]) => ({ name, count })).sort((a, b) => b.count - a.count)
  const amounts = recent.filter(invoice => typeof invoice.amount === 'number' && Number.isFinite(invoice.amount)).slice(0, 10).map(invoice => ({ name: invoice.invoice_id, amount: invoice.amount }))
  const tooltipStyle = { backgroundColor: '#131f33', border: '1px solid #40536d', borderRadius: 8, color: '#f1f5f9' }

  const metricCards = [
    {
      label: 'Invoices',
      key: 'total_invoices' as const,
      tone: 'text-foreground',
      icon: 'invoice' as const,
      iconTone: 'bg-primary/10 text-primary',
    },
    {
      label: 'Flagged for review',
      key: 'flagged_invoices' as const,
      tone: 'text-critical',
      icon: 'invoice' as const,
      iconTone: 'bg-critical/10 text-critical',
    },
    {
      label: 'Vendors',
      key: 'total_vendors' as const,
      tone: 'text-sage',
      icon: 'vendor' as const,
      iconTone: 'bg-sage/10 text-sage',
    },
  ]

  return (
    <div className="space-y-5 sm:space-y-6">
      <PageHeader
        title="Dashboard"
        description="A concise view of current invoice, vendor, and investigation data."
        actions={
          <Button
            variant="secondary"
            onClick={() => void load()}
            disabled={loading}
          >
            <Icon name="panel" size={16} />
            {loading ? 'Refreshing...' : 'Refresh'}
          </Button>
        }
      />

      {loading && !data.summary.data && (
        <LoadingState label="Loading dashboard..." />
      )}

      {data.summary.error && !data.summary.data && (
        <DataError label="Dashboard summary" />
      )}

      {/* Dashboard metric cards */}

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {metricCards.map((item) => {
          const metric = metrics?.[item.key]

          return (
            <Card
              key={item.key}
              className="transition-colors duration-200 hover:border-primary/30"
            >
              <CardContent className="p-4 sm:p-5">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-xs font-medium text-muted-foreground">
                      <button type="button" className="text-left hover:text-primary-hover hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" onClick={() => onNavigate(item.key === 'total_vendors' ? 'Vendor Intelligence' : 'Invoice Intelligence')}>
                        {item.label}
                      </button>
                    </p>

                    <p
                      className={`mt-2 text-3xl font-semibold tracking-tight tabular-nums ${item.tone}`}
                    >
                      {number(metric?.value)}
                    </p>
                  </div>

                  <div
                    className={`flex size-10 shrink-0 items-center justify-center rounded-lg ${item.iconTone}`}
                  >
                    <Icon name={item.icon} size={20} />
                  </div>
                </div>

                {!metric?.available && metric?.reason && (
                  <p className="mt-2 text-xs text-muted-foreground">
                    {metric.reason}
                  </p>
                )}
              </CardContent>
            </Card>
          )
        })}
        <Card>
          <CardContent className="p-4 sm:p-5">
            <p className="text-xs font-medium text-muted-foreground">Invoice flag rate</p>
            <p className="mt-2 text-3xl font-semibold tabular-nums text-warning">{flagRate === null ? 'Unavailable' : `${flagRate}%`}</p>
            <p className="mt-2 text-xs text-muted-foreground">Share flagged for human review</p>
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-5 xl:grid-cols-2">
        <Card className="min-w-0">
          <CardHeader><CardTitle>Invoice review distribution</CardTitle><p className="text-xs text-muted-foreground">All invoices in the dashboard summary</p></CardHeader>
          <CardContent>
            {validCounts && Number(total) > 0 ? <>
              <div className="h-64 w-full min-w-0">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart><Pie data={distribution} dataKey="value" nameKey="name" innerRadius="60%" outerRadius="85%" stroke="none">{distribution.map(item => <Cell key={item.name} fill={item.color} />)}</Pie><Tooltip contentStyle={tooltipStyle} itemStyle={{color:'#f1f5f9'}} /></PieChart>
                </ResponsiveContainer>
              </div>
              <div className="flex flex-wrap justify-center gap-5 text-sm">{distribution.map(item => <span key={item.name} className="flex items-center gap-2"><span className="size-3 rounded-full" style={{backgroundColor:item.color}} />{item.name}: {number(item.value)}</span>)}</div>
            </> : <EmptyState title="Distribution unavailable" description="No valid nonzero invoice totals are available." />}
          </CardContent>
        </Card>
        <Card className="min-w-0">
          <CardHeader><CardTitle>Recent detection signals</CardTitle><p className="text-xs text-muted-foreground">Across {recent.length} returned flagged invoices; signals may overlap.</p></CardHeader>
          <CardContent>
            {signals.length ? <div style={{height:Math.max(240, signals.length * 42 + 40)}} className="w-full min-w-0"><ResponsiveContainer width="100%" height="100%"><BarChart data={signals} layout="vertical" margin={{left:8,right:16}}><CartesianGrid stroke="#26364d" strokeDasharray="3 3" horizontal={false}/><XAxis type="number" allowDecimals={false} tick={{fill:'#94a3b8',fontSize:11}}/><YAxis type="category" dataKey="name" width={120} tick={{fill:'#cbd5e1',fontSize:11}}/><Tooltip contentStyle={tooltipStyle} itemStyle={{color:'#f1f5f9'}} cursor={{fill:'#1e2d44'}}/><Bar dataKey="count" name="Invoices" fill="#a78bfa" radius={[0,5,5,0]}/></BarChart></ResponsiveContainer></div> : <EmptyState title="No signal breakdown available" description="No detection sources were returned for the recent invoice sample." />}
          </CardContent>
        </Card>
        <Card className="min-w-0 xl:col-span-2">
          <CardHeader><CardTitle>Recent flagged invoice amounts</CardTitle><p className="text-xs text-muted-foreground">Up to 10 returned records with numeric amounts; not a monthly trend.</p></CardHeader>
          <CardContent>{amounts.length ? <div className="h-72 w-full min-w-0"><ResponsiveContainer width="100%" height="100%"><BarChart data={amounts} margin={{top:8,right:16,bottom:24,left:12}}><CartesianGrid stroke="#26364d" strokeDasharray="3 3" vertical={false}/><XAxis dataKey="name" tick={{fill:'#94a3b8',fontSize:10}} interval={0} angle={-25} textAnchor="end"/><YAxis width={85} tick={{fill:'#94a3b8',fontSize:11}}/><Tooltip contentStyle={tooltipStyle} itemStyle={{color:'#f1f5f9'}} cursor={{fill:'#1e2d44'}}/><Bar dataKey="amount" name="Invoice amount" fill="#3b82f6" radius={[5,5,0,0]}/></BarChart></ResponsiveContainer></div> : <EmptyState title="Invoice amounts unavailable" description="No numeric amounts were returned in the recent flagged invoice sample." />}</CardContent>
        </Card>
      </div>

      {/* Quick actions */}

      <Card>
        <CardHeader className="pb-3">
          <CardTitle>Quick actions</CardTitle>
        </CardHeader>

        <CardContent className="flex flex-col gap-3 pt-0 sm:flex-row">
          <Button
            onClick={() => onNavigate('Invoice Intelligence')}
            className="justify-start sm:justify-center"
          >
            <Icon name="invoice" size={16} />
            Investigate Invoice
          </Button>

          <Button
            variant="secondary"
            onClick={() => onNavigate('Vendor Intelligence')}
            className="justify-start sm:justify-center"
          >
            <Icon name="vendor" size={16} />
            Investigate Vendor
          </Button>
        </CardContent>
      </Card>

      {/* Investigation and flagged invoice panels */}

      <div className="grid gap-5 xl:grid-cols-2">

        {/* Recent investigations */}

        <Card>
          <CardHeader className="flex-row items-center justify-between gap-3">
            <div>
              <CardTitle>Recent investigations</CardTitle>

              <p className="mt-1 text-xs text-muted-foreground">
                Latest records from the current MongoDB-backed API
              </p>
            </div>

            <StatusBadge
              tone={
                data.activity.data?.investigations_available
                  ? 'sage'
                  : 'neutral'
              }
            >
              {data.activity.data?.investigations_available
                ? 'Available'
                : 'Unavailable'}
            </StatusBadge>
          </CardHeader>

          <CardContent className="pt-0">
            {data.activity.error ? (
              <DataError label="Investigation records" />
            ) : !data.activity.data ? (
              <LoadingState label="Loading investigations..." />
            ) : !data.activity.data.investigations_available ? (
              <EmptyState
                title="Investigation data unavailable"
                description={
                  data.activity.data.investigations_reason ??
                  data.activity.data.note
                }
              />
            ) : data.activity.data.investigations.length === 0 ? (
              <EmptyState
                title="No investigation records returned"
                description="No records were provided by the current investigation source."
              />
            ) : (
              <div className="divide-y divide-border overflow-hidden rounded-lg border border-border">
                {data.activity.data.investigations
                  .slice(0, 5)
                  .map((item) => (
                    <div
                      key={item.investigation_id}
                      className="flex items-center justify-between gap-3 p-3 transition-colors hover:bg-surface-hover"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-sm font-medium text-foreground">
                          {item.vendor_name ?? item.vendor_id}
                        </p>

                        <p className="mt-1 truncate text-xs text-muted-foreground">
                          {item.investigation_id}
                          {item.invoice_id
                            ? ` · ${item.invoice_id}`
                            : ''}
                          {' · '}
                          {date(item.created_at)}
                        </p>
                      </div>

                      <StatusBadge>{item.status}</StatusBadge>
                    </div>
                  ))}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Flagged invoices */}

        <Card>
          <CardHeader className="flex-row items-center justify-between gap-3">
            <div>
              <CardTitle>Flagged invoices</CardTitle>

              <p className="mt-1 text-xs text-muted-foreground">
                Automated review signals for human auditors
              </p>
            </div>

            <StatusBadge tone="warning">
              Review signals
            </StatusBadge>
          </CardHeader>

          <CardContent className="pt-0">
            {data.invoices.error ? (
              <DataError label="Flagged invoices" />
            ) : !data.invoices.data ? (
              <LoadingState label="Loading flagged invoices..." />
            ) : !data.invoices.data.available ||
              data.invoices.data.items.length === 0 ? (
              <EmptyState
                title="No flagged invoice rows available"
                description={data.invoices.data.note}
              />
            ) : (
              <div className="divide-y divide-border overflow-hidden rounded-lg border border-border">
                {data.invoices.data.items
                  .slice(0, 5)
                  .map((invoice) => (
                    <button
                      key={invoice.invoice_id}
                      type="button"
                      onClick={() =>
                        onNavigate('Invoice Intelligence')
                      }
                      className="group flex w-full items-start justify-between gap-3 p-3 text-left transition-colors duration-200 hover:bg-surface-hover"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-sm font-semibold text-primary-hover group-hover:underline">
                          {invoice.invoice_id}
                        </p>

                        <p className="mt-1 truncate text-xs text-muted-foreground">
                          {invoice.vendor_name ??
                            invoice.vendor_id ??
                            'Vendor unavailable'}
                          {' · '}
                          {date(invoice.invoice_date)}
                        </p>

                        <div className="mt-2 flex flex-wrap gap-1">
                          {invoice.detection_sources.length ? (
                            invoice.detection_sources.map(
                              (source) => (
                                <StatusBadge
                                  key={source}
                                  tone="warning"
                                >
                                  {source}
                                </StatusBadge>
                              ),
                            )
                          ) : (
                            <span className="text-xs text-muted-foreground">
                              Signal details unavailable
                            </span>
                          )}
                        </div>
                      </div>

                      <span className="shrink-0 text-sm font-semibold tabular-nums text-foreground">
                        {number(invoice.amount)}
                      </span>
                    </button>
                  ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Dashboard footer */}

      <div className="flex flex-col justify-between gap-2 border-t border-border pt-4 text-[11px] text-muted-foreground sm:flex-row">
        <p>
          Automated flags are review signals, not confirmed fraud.
          Human auditors make final decisions.
        </p>

        <p>
          {refreshedAt
            ? `Updated ${refreshedAt.toLocaleTimeString()}`
            : ''}
        </p>
      </div>
    </div>
  )
}

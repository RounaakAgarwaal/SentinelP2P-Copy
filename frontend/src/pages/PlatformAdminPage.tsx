import { useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { LoadingState } from '@/components/ui/loading-state'
import { getPlatformCompanies, getPlatformCompanyRecords, setPlatformCompanyStatus, type PlatformCompany } from '@/services/api'

const datasets = ['invoices', 'vendors', 'employees', 'purchase_orders', 'contracts'] as const
type Dataset = typeof datasets[number]

export default function PlatformAdminPage({ username, onLogout }: { username: string; onLogout: () => Promise<void> }) {
  const [companies, setCompanies] = useState<PlatformCompany[]>([])
  const [selected, setSelected] = useState<PlatformCompany | null>(null)
  const [dataset, setDataset] = useState<Dataset>('invoices')
  const [records, setRecords] = useState<Record<string, unknown>[]>([])
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [loading, setLoading] = useState(true)
  const [recordsLoading, setRecordsLoading] = useState(false)
  const [statusUpdating, setStatusUpdating] = useState(false)
  const [error, setError] = useState('')
  const pageSize = 25

  useEffect(() => {
    getPlatformCompanies()
      .then((response) => setCompanies(response.companies))
      .catch((caught) => setError(caught instanceof Error ? caught.message : 'Could not load companies'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    if (!selected) return
    setRecordsLoading(true)
    getPlatformCompanyRecords(selected.organization_id, dataset, pageSize, offset)
      .then((response) => {
        setRecords(response.records)
        setTotal(response.total)
      })
      .catch((caught) => setError(caught instanceof Error ? caught.message : 'Could not load company records'))
      .finally(() => setRecordsLoading(false))
  }, [selected, dataset, offset])

  function chooseCompany(company: PlatformCompany) {
    setSelected(company)
    setDataset('invoices')
    setOffset(0)
    setError('')
  }

  async function toggleCompanyStatus() {
    if (!selected) return
    const nextActive = !selected.active
    const action = nextActive ? 'reactivate' : 'deactivate'
    if (!window.confirm(`${action === 'deactivate' ? 'Deactivate' : 'Reactivate'} ${selected.name}? Company records will be retained.`)) return
    const reason = window.prompt(`Reason to ${action} this company (required):`)?.trim()
    if (!reason || reason.length < 3) {
      setError('Please enter a reason of at least 3 characters.')
      return
    }

    setStatusUpdating(true)
    setError('')
    try {
      await setPlatformCompanyStatus(selected.organization_id, nextActive, reason)
      const updated = { ...selected, active: nextActive }
      setSelected(updated)
      setCompanies((current) => current.map((company) =>
        company.organization_id === updated.organization_id ? updated : company,
      ))
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Could not update company status')
    } finally {
      setStatusUpdating(false)
    }
  }

  return (
    <div className="min-h-screen bg-[#080f1e] text-slate-100">
      <header className="flex items-center justify-between border-b border-slate-700 bg-[#0d1728] px-5 py-4 sm:px-8">
        <div>
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-cyan-300">SentinelP2P · Platform operations</p>
          <h1 className="mt-1 text-xl font-semibold">Administrator Console</h1>
        </div>
        <div className="flex items-center gap-3">
          <span className="hidden text-sm text-slate-400 sm:inline">{username}</span>
          <Button variant="outline" onClick={() => void onLogout()}>Sign out</Button>
        </div>
      </header>
      <main className="mx-auto max-w-[1500px] space-y-6 p-4 sm:p-8">
        <section>
          <p className="max-w-3xl text-sm leading-6 text-slate-400">Platform-wide company directory and authorized, audited access to organization records. Company workspaces remain isolated from one another.</p>
        </section>
        {error && <div role="alert" className="rounded-lg border border-red-500/30 bg-red-950/40 p-3 text-sm text-red-300">{error}</div>}
        {loading ? <LoadingState label="Loading companies..." /> : (
          <div className="grid gap-5 xl:grid-cols-[340px_minmax(0,1fr)]">
            <Card className="border-slate-700 bg-[#0d1728] text-slate-100">
              <CardHeader><CardTitle>Company directory · {companies.length}</CardTitle></CardHeader>
              <CardContent className="space-y-2">
                {companies.length === 0 && <p className="text-sm text-slate-400">No companies registered yet. Synthetic ABC demo data can be seeded from the project scripts.</p>}
                {companies.map((company) => (
                  <button
                    key={company.organization_id}
                    type="button"
                    onClick={() => chooseCompany(company)}
                    className={`w-full rounded-lg border p-3 text-left transition-colors ${selected?.organization_id === company.organization_id ? 'border-cyan-400 bg-cyan-950/40' : 'border-slate-700 hover:bg-slate-800/60'}`}
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="truncate text-sm font-medium">{company.name}</span>
                      {company.synthetic && <span className="rounded bg-amber-900/50 px-2 py-0.5 text-[10px] text-amber-200">SYNTHETIC</span>}
                    </span>
                    <span className="mt-1 block text-xs text-slate-400">{company.total_records.toLocaleString()} records · {company.active ? 'Active' : 'Inactive'}</span>
                  </button>
                ))}
              </CardContent>
            </Card>

            <Card className="min-w-0 border-slate-700 bg-[#0d1728] text-slate-100">
              <CardHeader>
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <CardTitle>{selected ? selected.name : 'Select a company'}</CardTitle>
                    {selected && <p className="mt-1 text-xs text-slate-400">{selected.active ? 'Active company' : 'Deactivated · records retained'}</p>}
                  </div>
                  {selected && <Button
                    variant="outline"
                    disabled={statusUpdating}
                    onClick={() => void toggleCompanyStatus()}
                  >
                    {statusUpdating ? 'Updating...' : selected.active ? 'Deactivate company' : 'Reactivate company'}
                  </Button>}
                </div>
                {selected && <p className="break-all text-xs text-slate-400">{selected.organization_id}</p>}
              </CardHeader>
              <CardContent>
                {!selected ? <p className="text-sm text-slate-400">Choose a company to review its dataset counts and records.</p> : (
                  <>
                    <div className="mb-5 grid grid-cols-2 gap-2 sm:grid-cols-5">
                      {datasets.map((name) => (
                        <button key={name} type="button" onClick={() => { setDataset(name); setOffset(0) }} className={`rounded-lg border p-3 text-left ${dataset === name ? 'border-cyan-400 bg-cyan-950/40' : 'border-slate-700'}`}>
                          <span className="block text-[11px] capitalize text-slate-400">{name.replaceAll('_', ' ')}</span>
                          <span className="mt-1 block text-lg font-semibold">{(selected.record_counts[name] ?? 0).toLocaleString()}</span>
                        </button>
                      ))}
                    </div>
                    <div className="mb-3 flex items-center justify-between gap-2">
                      <h2 className="text-sm font-medium capitalize">{dataset.replaceAll('_', ' ')} · {total.toLocaleString()} records</h2>
                      <div className="flex gap-2">
                        <Button variant="outline" size="sm" disabled={offset === 0 || recordsLoading} onClick={() => setOffset(Math.max(0, offset - pageSize))}>Previous</Button>
                        <Button variant="outline" size="sm" disabled={offset + pageSize >= total || recordsLoading} onClick={() => setOffset(offset + pageSize)}>Next</Button>
                      </div>
                    </div>
                    {recordsLoading ? <LoadingState label="Loading records..." /> : records.length === 0 ? <p className="py-8 text-center text-sm text-slate-400">No records in this dataset.</p> : (
                      <div className="max-h-[560px] overflow-auto rounded-lg border border-slate-700">
                        <table className="min-w-full text-left text-xs">
                          <thead className="sticky top-0 bg-slate-900 text-slate-300"><tr>{Object.keys(records[0]).map((key) => <th key={key} className="whitespace-nowrap px-3 py-2 font-semibold">{key}</th>)}</tr></thead>
                          <tbody>{records.map((record, index) => <tr key={String(record.invoice_id ?? record.vendor_id ?? record.employee_id ?? record.po_id ?? record.contract_id ?? index)} className="border-t border-slate-800">{Object.entries(record).map(([key, value]) => <td key={key} className="max-w-64 truncate px-3 py-2 text-slate-300">{String(value ?? '')}</td>)}</tr>)}</tbody>
                        </table>
                      </div>
                    )}
                    <p className="mt-3 text-[11px] text-slate-500">Showing {total === 0 ? 0 : offset + 1}–{Math.min(offset + pageSize, total)} of {total.toLocaleString()}. Record access is audit logged.</p>
                  </>
                )}
              </CardContent>
            </Card>
          </div>
        )}
      </main>
    </div>
  )
}

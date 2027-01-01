import { useEffect, useState, type ChangeEvent } from 'react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { PageHeader } from '@/components/ui/page-header'
import { getDataTemplate, getImportHistory, importCompanyData } from '@/services/api'

const datasets = ['employees', 'vendors', 'invoices', 'purchase_orders', 'contracts']

export default function DataManagementPage() {
  const [dataset, setDataset] = useState('employees')
  const [file, setFile] = useState<File | null>(null)
  const [result, setResult] = useState<Record<string, unknown> | null>(null)
  const [history, setHistory] = useState<Array<Record<string, unknown>>>([])
  const [error, setError] = useState('')

  useEffect(() => { getImportHistory().then((response) => setHistory(response.items)).catch(() => setHistory([])) }, [])

  function chooseFile(event: ChangeEvent<HTMLInputElement>) {
    setFile(event.target.files?.[0] ?? null)
  }

  async function downloadTemplate() {
    const template = await getDataTemplate(dataset)
    const blob = new Blob([template.csv], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = template.filename
    link.click()
    URL.revokeObjectURL(url)
  }

  async function upload() {
    if (!file) return
    setError('')
    setResult(null)
    try {
      const response = await importCompanyData(dataset, file)
      setResult(response)
      setHistory(await getImportHistory().then((value) => value.items))
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Import failed')
    }
  }

  return (
    <div>
      <PageHeader eyebrow="Onboarding" title="Data Management" description="Import organization-owned employees, vendors, invoices, purchase orders, and contracts." />
      <div className="grid gap-5 lg:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Upload company data</CardTitle></CardHeader>
          <CardContent className="space-y-4">
            <label className="block text-xs text-muted-foreground">Dataset
              <select value={dataset} onChange={(event) => setDataset(event.target.value)} className="mt-1 h-10 w-full rounded-md border border-border bg-background px-3 text-sm">
                {datasets.map((item) => <option key={item} value={item}>{item.replaceAll('_', ' ')}</option>)}
              </select>
            </label>
            <input type="file" accept=".csv,.xlsx" onChange={chooseFile} className="block w-full text-sm" />
            <div className="flex gap-2"><Button variant="outline" onClick={() => void downloadTemplate()}>Download CSV template</Button><Button onClick={() => void upload()} disabled={!file}>Import dataset</Button></div>
            {error && <div role="alert" className="rounded-lg border border-critical/25 bg-critical/10 p-3 text-sm text-critical">{error}</div>}
            {result && <pre className="max-h-60 overflow-auto rounded-lg border border-border bg-background p-3 text-xs">{JSON.stringify(result, null, 2)}</pre>}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Import history</CardTitle></CardHeader>
          <CardContent>
            {history.length === 0 ? <p className="text-sm text-muted-foreground">No imports yet.</p> : <div className="space-y-2">{history.map((item) => <div key={String(item.import_id)} className="rounded-lg border border-border p-3 text-xs"><p className="font-medium">{String(item.dataset)} · {String(item.filename)}</p><p className="mt-1 text-muted-foreground">{String(item.imported_rows)} imported · {String(item.error_count)} errors</p></div>)}</div>}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}

import { useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { LoadingState } from '@/components/ui/loading-state'
import { PageHeader } from '@/components/ui/page-header'
import { getPolicies, testPolicy, updatePolicies, type PolicyRule } from '@/services/api'

export default function PolicyManagementPage() {
  const [rules, setRules] = useState<PolicyRule[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [reason, setReason] = useState('')
  const [testValue, setTestValue] = useState('75000')
  const [testResult, setTestResult] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    getPolicies()
      .then((response) => setRules(response.rules))
      .catch((caught) => setError(caught instanceof Error ? caught.message : 'Policies unavailable'))
      .finally(() => setLoading(false))
  }, [])

  function updateRule(ruleId: string, changes: Partial<PolicyRule>) {
    setRules((current) => current.map((rule) => rule.rule_id === ruleId ? { ...rule, ...changes } : rule))
  }

  async function save() {
    if (!reason.trim()) {
      setError('A change reason is required')
      return
    }
    setSaving(true)
    setError('')
    try {
      const response = await updatePolicies(rules, reason)
      setRules(response.rules)
      setReason('')
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Policy update failed')
    } finally {
      setSaving(false)
    }
  }

  async function runTest(ruleId: string) {
    setTestResult('')
    try {
      const result = await testPolicy(ruleId, Number(testValue))
      setTestResult(JSON.stringify(result))
    } catch (caught) {
      setTestResult(caught instanceof Error ? caught.message : 'Policy test failed')
    }
  }

  if (loading) return <LoadingState label="Loading financial policies..." />

  return (
    <div>
      <PageHeader eyebrow="Governance" title="Policy and Rule Management" description="Configure organization-specific financial thresholds. Unset rules remain not configured." />
      {error && <div role="alert" className="mb-4 rounded-lg border border-critical/25 bg-critical/10 px-4 py-3 text-sm text-critical">{error}</div>}
      <Card>
        <CardHeader><CardTitle>Active rule configuration</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          {rules.map((rule) => (
            <div key={rule.rule_id} className="grid gap-3 rounded-lg border border-border p-4 md:grid-cols-[minmax(180px,1fr)_100px_140px_140px_90px] md:items-end">
              <div><p className="text-sm font-medium">{rule.name}</p><p className="mt-1 text-xs text-muted-foreground">{rule.rule_id}</p></div>
              <label className="text-xs text-muted-foreground">Enabled
                <input type="checkbox" checked={rule.enabled} onChange={(event) => updateRule(rule.rule_id, { enabled: event.target.checked })} className="ml-2 accent-primary" />
              </label>
              <label className="text-xs text-muted-foreground">Threshold
                <Input type="number" value={rule.threshold ?? ''} onChange={(event) => updateRule(rule.rule_id, { threshold: event.target.value === '' ? null : Number(event.target.value) })} className="mt-1 h-9" />
              </label>
              <label className="text-xs text-muted-foreground">Tolerance / days
                <Input type="number" value={rule.tolerance ?? rule.period_days ?? ''} onChange={(event) => updateRule(rule.rule_id, rule.tolerance !== null && rule.tolerance !== undefined ? { tolerance: event.target.value === '' ? null : Number(event.target.value) } : { period_days: event.target.value === '' ? null : Number(event.target.value) })} className="mt-1 h-9" />
              </label>
              <div className="flex gap-2">
                <select aria-label="Severity" value={rule.severity} onChange={(event) => updateRule(rule.rule_id, { severity: event.target.value as PolicyRule['severity'] })} className="h-9 rounded-md border border-border bg-background px-2 text-xs">
                  <option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option><option value="critical">Critical</option>
                </select>
                <Button variant="outline" size="sm" onClick={() => void runTest(rule.rule_id)}>Test</Button>
              </div>
            </div>
          ))}
          <div className="grid gap-3 pt-3 md:grid-cols-[1fr_180px_180px]">
            <Input placeholder="Required change reason" value={reason} onChange={(event) => setReason(event.target.value)} />
            <Input type="number" aria-label="Test actual value" value={testValue} onChange={(event) => setTestValue(event.target.value)} />
            <Button onClick={save} disabled={saving}>{saving ? 'Saving...' : 'Publish new policy version'}</Button>
          </div>
          {testResult && <pre className="overflow-auto rounded-lg border border-border bg-background p-3 text-xs">{testResult}</pre>}
        </CardContent>
      </Card>
    </div>
  )
}

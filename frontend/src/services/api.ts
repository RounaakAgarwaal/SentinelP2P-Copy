import type {
  DashboardActivity,
  DashboardSummary,
  DetectionOverview,
  HealthResponse,
  InvoiceDetail,
  InvoiceInvestigationsResponse,
  InvoiceListResponse,
  StartInvoiceInvestigationResponse,
  StartVendorInvestigationResponse,
  VendorDetail,
  VendorListResponse,
  RecentInvoices,
  RiskDistribution,
  VendorSignals,
  NetworkGraph,
  NetworkNodeDetail,
  NetworkEntityType,
  AIChatRequest,
  AIChatResponse,
  InvoiceUploadResponse,
  InvoicePdfExtractionResponse,
  StructuredInvoiceExtractionResponse,
} from '@/types/api'

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')

async function authenticatedFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  const method = (init.method || 'GET').toUpperCase()
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && typeof document !== 'undefined') {
    const csrfCookie = document.cookie
      .split('; ')
      .find((item) => item.startsWith('sentinel_csrf='))
    if (csrfCookie) headers.set('X-CSRF-Token', decodeURIComponent(csrfCookie.split('=').slice(1).join('=')))
  }
  const response = await fetch(input, { ...init, headers, credentials: 'include' })
  if (response.status === 401 && typeof window !== 'undefined') {
    window.dispatchEvent(new Event('sentinel:unauthorized'))
  }
  return response
}

export interface AuthResponse {
  authenticated: boolean
  username?: string | null
  role?: string | null
  organization_id?: string | null
}

export interface PlatformCompany {
  organization_id: string
  name: string
  active: boolean
  synthetic: boolean
  created_at: string | null
  record_counts: Record<'invoices' | 'vendors' | 'employees' | 'purchase_orders' | 'contracts', number>
  total_records: number
}

export async function getPlatformCompanies(): Promise<{ companies: PlatformCompany[]; total: number }> {
  return getJson('/platform/companies')
}

export async function getPlatformCompanyRecords(
  organizationId: string,
  dataset: string,
  limit: number,
  offset: number,
): Promise<{ organization_id: string; company_name: string; dataset: string; records: Record<string, unknown>[]; total: number }> {
  const query = new URLSearchParams({ dataset, limit: String(limit), offset: String(offset) })
  return getJson(`/platform/companies/${encodeURIComponent(organizationId)}/records?${query}`)
}

export async function setPlatformCompanyStatus(
  organizationId: string,
  active: boolean,
  reason: string,
): Promise<{ organization_id: string; active: boolean; changed: boolean }> {
  const response = await authenticatedFetch(
    `${API_BASE_URL}/platform/companies/${encodeURIComponent(organizationId)}/status`,
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ active, reason }),
    },
  )
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null
    throw new Error(body?.detail || 'Could not update company status')
  }
  return response.json() as Promise<{ organization_id: string; active: boolean; changed: boolean }>
}

export function setAuthRole(role?: string | null) {
  if (typeof window !== 'undefined') {
    if (role) window.localStorage.setItem('sentinel_role', role)
    else window.localStorage.removeItem('sentinel_role')
  }
}

function tenantRequest(path: string): string {
  if (typeof window !== 'undefined' && window.localStorage.getItem('sentinel_role') !== 'platform_admin') {
    if (path === '/dashboard/summary') return '/tenant/dashboard/summary'
    if (path === '/dashboard/risk-distribution') return '/tenant/dashboard/risk-distribution'
    if (path === '/dashboard/detections') return '/tenant/dashboard/detections'
    if (path.startsWith('/dashboard/recent-invoices')) return '/tenant/dashboard/recent-invoices'
    if (path.startsWith('/dashboard/vendors')) return '/tenant/dashboard/vendors'
    if (path.startsWith('/dashboard/activity')) return '/tenant/dashboard/activity'
    if (path === '/invoices' || path.startsWith('/invoices?')) return '/tenant/invoices'
    if (path === '/vendors' || path.startsWith('/vendors?')) return '/tenant/vendors'
    if (path === '/network' || path.startsWith('/network?')) return '/tenant/network'
  }
  return path
}

export interface CompanyRegistration {
  company_name: string
  administrator_name: string
  business_email: string
  password: string
  password_confirmation: string
}

export async function getCurrentUser(): Promise<AuthResponse> {
  const response = await authenticatedFetch(`${API_BASE_URL}/auth/me`)
  if (!response.ok) throw new Error(`Authentication check failed with HTTP ${response.status}`)
  return response.json() as Promise<AuthResponse>
}

export async function loginAdmin(username: string, password: string): Promise<AuthResponse> {
  const response = await fetch(`${API_BASE_URL}/auth/login`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null
    throw new Error(body?.detail || `Login failed with HTTP ${response.status}`)
  }
  return response.json() as Promise<AuthResponse>
}

export async function loginCompany(businessEmail: string, password: string): Promise<AuthResponse> {
  const response = await fetch(`${API_BASE_URL}/auth/login`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: businessEmail, password }),
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null
    throw new Error(body?.detail || `Login failed with HTTP ${response.status}`)
  }
  return response.json() as Promise<AuthResponse>
}

export async function registerCompany(payload: CompanyRegistration): Promise<AuthResponse> {
  const response = await fetch(`${API_BASE_URL}/auth/register`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string | object } | null
    const detail = typeof body?.detail === 'string' ? body.detail : 'Registration failed'
    throw new Error(detail)
  }
  return response.json() as Promise<AuthResponse>
}

export async function requestCompanyPasswordReset(email: string): Promise<void> {
  const response = await fetch(`${API_BASE_URL}/auth/password-reset/request`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email }),
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null
    throw new Error(body?.detail || `Password reset request failed with HTTP ${response.status}`)
  }
}

export async function resetCompanyPassword(
  token: string,
  password: string,
  passwordConfirmation: string,
): Promise<void> {
  const response = await fetch(`${API_BASE_URL}/auth/password-reset/confirm`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      token,
      password,
      password_confirmation: passwordConfirmation,
    }),
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null
    throw new Error(body?.detail || `Password reset failed with HTTP ${response.status}`)
  }
}

export interface PolicyRule {
  rule_id: string
  name: string
  enabled: boolean
  threshold?: number | null
  tolerance?: number | null
  period_days?: number | null
  severity: 'low' | 'medium' | 'high' | 'critical'
  currency?: string | null
  description?: string | null
}

export interface PoliciesResponse {
  organization_id: string
  version: number
  status: 'configured' | 'not_configured'
  rules: PolicyRule[]
}

export async function getPolicies(): Promise<PoliciesResponse> {
  return getJson<PoliciesResponse>('/policies')
}

export async function updatePolicies(rules: PolicyRule[], changeReason: string): Promise<PoliciesResponse> {
  const response = await authenticatedFetch(`${API_BASE_URL}/policies`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rules, change_reason: changeReason }),
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null
    throw new Error(body?.detail || 'Policy update failed')
  }
  return response.json() as Promise<PoliciesResponse>
}

export async function testPolicy(ruleId: string, actualValue: number): Promise<Record<string, unknown>> {
  const response = await authenticatedFetch(`${API_BASE_URL}/policies/test`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rule_id: ruleId, actual_value: actualValue }),
  })
  if (!response.ok) throw new Error('Policy test failed')
  return response.json() as Promise<Record<string, unknown>>
}

export async function getDataTemplate(dataset: string): Promise<{ filename: string; csv: string; required_columns: string[] }> {
  return getJson(`/data/templates/${encodeURIComponent(dataset)}`)
}

export async function getImportHistory(): Promise<{ items: Array<Record<string, unknown>>; total: number }> {
  return getJson('/data/history')
}

export async function importCompanyData(dataset: string, file: File): Promise<Record<string, unknown>> {
  const formData = new FormData()
  formData.append('file', file)
  const response = await authenticatedFetch(`${API_BASE_URL}/data/import/${encodeURIComponent(dataset)}`, {
    method: 'POST',
    body: formData,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null
    throw new Error(body?.detail || 'Data import failed')
  }
  return response.json() as Promise<Record<string, unknown>>
}

export async function logoutAdmin(): Promise<void> {
  const response = await fetch(`${API_BASE_URL}/auth/logout`, { method: 'POST', credentials: 'include' })
  setAuthRole(null)
  if (!response.ok) throw new Error(`Logout failed with HTTP ${response.status}`)
}

export async function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const response = await fetch(`${API_BASE_URL}/health`, { signal, credentials: 'include' })
  if (!response.ok) throw new Error(`Health request failed with HTTP ${response.status}`)
  return response.json() as Promise<HealthResponse>
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await authenticatedFetch(`${API_BASE_URL}${tenantRequest(path)}`, { signal })
  if (!response.ok) throw new Error(`Request failed with HTTP ${response.status}`)
  return response.json() as Promise<T>
}

export const getDashboardSummary = (signal?: AbortSignal) => getJson<DashboardSummary>('/dashboard/summary', signal)
export const getRiskDistribution = (signal?: AbortSignal) => getJson<RiskDistribution>('/dashboard/risk-distribution', signal)
export const getDetectionOverview = (signal?: AbortSignal) => getJson<DetectionOverview>('/dashboard/detections', signal)
export const getRecentInvoices = (signal?: AbortSignal) => getJson<RecentInvoices>('/dashboard/recent-invoices?limit=8', signal)
export const getVendorSignals = (signal?: AbortSignal) => getJson<VendorSignals>('/dashboard/vendors?limit=6', signal)
export const getDashboardActivity = (signal?: AbortSignal) => getJson<DashboardActivity>('/dashboard/activity?limit=6', signal)

export interface InvoiceListParams {
  q?: string
  status?: 'all' | 'flagged' | 'clear'
  vendor_id?: string
  signal?: string
  sort_by?: 'invoice_id' | 'vendor_name' | 'amount' | 'date' | 'risk_score' | 'overall_status'
  sort_dir?: 'asc' | 'desc'
  limit?: number
  offset?: number
}

export function getInvoices(params: InvoiceListParams = {}, signal?: AbortSignal) {
  const query = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => { if (value !== undefined && value !== '') query.set(key, String(value)) })
  return getJson<InvoiceListResponse>(`/invoices?${query.toString()}`, signal)
}

export const getInvoice = (invoiceId: string, signal?: AbortSignal) => getJson<InvoiceDetail>(`/invoices/${encodeURIComponent(invoiceId)}`, signal)
export const getInvoiceInvestigations = (invoiceId: string, signal?: AbortSignal) => getJson<InvoiceInvestigationsResponse>(`/invoices/${encodeURIComponent(invoiceId)}/investigations`, signal)

async function postForJson<T>(path: string): Promise<T> {
  const response = await authenticatedFetch(`${API_BASE_URL}${path}`, { method: 'POST' })
  if (!response.ok) {
    const payload = await response.json().catch(() => null) as { detail?: string | { message?: string } } | null
    const detail = payload?.detail
    const message = typeof detail === 'string' ? detail : detail?.message
    throw new Error(message || `Request failed with HTTP ${response.status}`)
  }
  return response.json() as Promise<T>
}

export async function uploadInvoicePdf(file: File): Promise<InvoiceUploadResponse> {
  const formData = new FormData()
  formData.append('file', file)
  const response = await authenticatedFetch(`${API_BASE_URL}/invoices/uploads`, { method: 'POST', body: formData })
  if (!response.ok) {
    const payload = await response.json().catch(() => null) as { detail?: string } | null
    throw new Error(payload?.detail || `Upload failed with HTTP ${response.status}`)
  }
  return response.json() as Promise<InvoiceUploadResponse>
}

export const extractInvoicePdf = (uploadId: string) =>
  postForJson<InvoicePdfExtractionResponse>(`/invoices/uploads/${encodeURIComponent(uploadId)}/extract`)

export const extractInvoiceFields = (uploadId: string) =>
  postForJson<StructuredInvoiceExtractionResponse>(`/invoices/uploads/${encodeURIComponent(uploadId)}/structured-extract`)

export async function startInvoiceInvestigation(invoiceId: string): Promise<StartInvoiceInvestigationResponse> {
  const response = await authenticatedFetch(`${API_BASE_URL}/invoices/${encodeURIComponent(invoiceId)}/investigations`, { method: 'POST' })
  if (!response.ok) {
    const payload = await response.json().catch(() => null) as { detail?: string } | null
    throw new Error(payload?.detail || `Investigation request failed with HTTP ${response.status}`)
  }
  return response.json() as Promise<StartInvoiceInvestigationResponse>
}

export interface VendorListParams {
  q?: string
  status?: 'all' | 'flagged' | 'clear' | 'no_invoices'
  category?: string
  signal?: string
  sort_by?: 'vendor_id' | 'vendor_name' | 'invoice_count' | 'total_transaction_value' | 'flagged_invoice_count' | 'vendor_category'
  sort_dir?: 'asc' | 'desc'
  limit?: number
  offset?: number
}

export function getVendors(params: VendorListParams = {}, signal?: AbortSignal) {
  const query = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => { if (value !== undefined && value !== '') query.set(key, String(value)) })
  return getJson<VendorListResponse>(`/vendors?${query.toString()}`, signal)
}

export const getVendor = (vendorId: string, signal?: AbortSignal) => getJson<VendorDetail>(`/vendors/${encodeURIComponent(vendorId)}`, signal)

export async function startVendorInvestigation(vendorId: string): Promise<StartVendorInvestigationResponse> {
  const response = await authenticatedFetch(`${API_BASE_URL}/vendors/${encodeURIComponent(vendorId)}/investigations`, { method: 'POST' })
  if (!response.ok) {
    const payload = await response.json().catch(() => null) as { detail?: string } | null
    throw new Error(payload?.detail || `Investigation request failed with HTTP ${response.status}`)
  }
  return response.json() as Promise<StartVendorInvestigationResponse>
}

export interface NetworkParams {
  q?: string
  entity_type?: NetworkEntityType[]
  relationship_type?: string[]
  overview?: boolean
}

export function getNetworkGraph(params: NetworkParams = {}, signal?: AbortSignal) {
  const query = new URLSearchParams()
  if (params.q) query.set('q', params.q)
  if (params.overview) query.set('overview', 'true')
  params.entity_type?.forEach((value) => query.append('entity_type', value))
  params.relationship_type?.forEach((value) => query.append('relationship_type', value))
  return getJson<NetworkGraph>(`/network?${query.toString()}`, signal)
}

export const getNetworkNode = (type: NetworkEntityType, id: string, signal?: AbortSignal) =>
  getJson<NetworkNodeDetail>(`/network/nodes/${encodeURIComponent(type)}/${encodeURIComponent(id)}`, signal)

export async function postAIChat(payload: AIChatRequest, signal?: AbortSignal): Promise<AIChatResponse> {
  const role = typeof window !== 'undefined' ? window.localStorage.getItem('sentinel_role') : null
  const path = role && role !== 'platform_admin' ? '/tenant/ai/chat' : '/ai/chat'
  const response = await authenticatedFetch(`${API_BASE_URL}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null
    throw new Error(body?.detail || `Chat request failed with HTTP ${response.status}`)
  }
  return response.json() as Promise<AIChatResponse>
}

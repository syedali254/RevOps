/**
 * The single typed API client.
 *
 * Components never call `fetch` directly — every backend interaction goes
 * through this module so the frontend/backend boundary stays in one place.
 * No secrets live here; only the public local API base URL.
 */

import type {
  AuditReport,
  CallNote,
  Campaign,
  CampaignCreatePayload,
  CompanyDetail,
  CompanyListItem,
  CrmOutboxItem,
  DiscoveryRun,
  DiscoveryRunCreatePayload,
  Fact,
  Health,
  IcpPreset,
  ManualEventPayload,
  OutreachDraft,
  OutreachEvent,
  Overview,
  RunCreatePayload,
  SourceHealth,
  SourceRecord,
  StageEvent,
  SuppressionEntry,
  WorkflowRun,
} from './types';

const DEFAULT_BASE = 'http://127.0.0.1:8000';

export const API_BASE: string =
  (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, '') ?? DEFAULT_BASE;

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

function formatDetailItem(item: unknown): string {
  if (typeof item === 'string') return item;
  if (typeof item === 'object' && item !== null) {
    const record = item as Record<string, unknown>;
    if (typeof record.msg === 'string') {
      const loc = Array.isArray(record.loc) ? record.loc.slice(1).join('.') : '';
      return loc ? `${loc}: ${record.msg}` : record.msg;
    }
  }
  return String(item);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
      ...init,
    });
  } catch (error) {
    if (isAbortError(error)) throw error;
    throw new ApiError(
      0,
      `Cannot reach the backend at ${API_BASE}. Start it with: .venv\\Scripts\\uvicorn app.main:app --reload`,
    );
  }

  if (!response.ok) {
    let detail = `Request failed with status ${response.status}`;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === 'string') {
        detail = body.detail;
      } else if (Array.isArray(body.detail)) {
        detail = body.detail.map(formatDetailItem).join('; ');
      }
    } catch {
      /* keep the generic message */
    }
    throw new ApiError(response.status, detail);
  }

  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const api = {
  health: () => request<Health>('/api/health'),

  overview: () => request<Overview>('/api/overview'),

  sources: () => request<SourceHealth[]>('/api/sources'),

  listPresets: () => request<IcpPreset[]>('/api/presets'),

  listCampaigns: () => request<Campaign[]>('/api/campaigns'),

  createCampaign: (payload: CampaignCreatePayload) =>
    request<Campaign>('/api/campaigns', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getCampaign: (id: number) => request<Campaign>(`/api/campaigns/${id}`),

  deleteCampaign: (id: number) =>
    request<void>(`/api/campaigns/${id}`, { method: 'DELETE' }),

  launchCampaignPipeline: (campaignId: number, maxResults = 10, autoEnrich = true) =>
    request<WorkflowRun>(`/api/campaigns/${campaignId}/launch`, {
      method: 'POST',
      body: JSON.stringify({ max_results: maxResults, auto_enrich: autoEnrich }),
    }),

  listRuns: (campaignId?: number) =>
    request<WorkflowRun[]>(
      campaignId ? `/api/runs?campaign_id=${campaignId}` : '/api/runs',
    ),

  getRun: (id: number) => request<WorkflowRun>(`/api/runs/${id}`),

  createRun: (payload: RunCreatePayload) =>
    request<WorkflowRun>('/api/runs', { method: 'POST', body: JSON.stringify(payload) }),

  retryRun: (id: number) =>
    request<WorkflowRun>(`/api/runs/${id}/retry`, { method: 'POST' }),

  pauseRun: (id: number) =>
    request<WorkflowRun>(`/api/runs/${id}/pause`, { method: 'POST' }),

  resumeRun: (id: number) =>
    request<WorkflowRun>(`/api/runs/${id}/resume`, { method: 'POST' }),

  logManualEvent: (runId: number, payload: ManualEventPayload) =>
    request<StageEvent>(`/api/runs/${runId}/events`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Discovery runs
  listDiscoveryRuns: (campaignId?: number) =>
    request<DiscoveryRun[]>(
      campaignId ? `/api/discovery?campaign_id=${campaignId}` : '/api/discovery',
    ),

  getDiscoveryRun: (id: number) => request<DiscoveryRun>(`/api/discovery/${id}`),

  createDiscoveryRun: (payload: DiscoveryRunCreatePayload) =>
    request<DiscoveryRun>('/api/discovery', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Companies & Intelligence
  listAllCompanies: (params?: {
    campaign_id?: number;
    qualification_status?: string;
    workflow_status?: string;
    search?: string;
  }) => {
    const qs = new URLSearchParams();
    if (params?.campaign_id) qs.set('campaign_id', String(params.campaign_id));
    if (params?.qualification_status) qs.set('qualification_status', params.qualification_status);
    if (params?.workflow_status) qs.set('workflow_status', params.workflow_status);
    if (params?.search) qs.set('search', params.search);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<CompanyListItem[]>(`/api/companies${suffix}`);
  },

  listCompanySources: (companyId: number) =>
    request<SourceRecord[]>(`/api/companies/${companyId}/sources`),

  listCompanies: (campaignId: number) =>
    request<CompanyListItem[]>(`/api/campaigns/${campaignId}/companies`),

  getCompany: (companyId: number) => request<CompanyDetail>(`/api/companies/${companyId}`),

  regenerateResearch: (companyId: number) =>
    request<CompanyDetail>(`/api/companies/${companyId}/regenerate-research`, { method: 'POST' }),

  // Review & Approval
  listCompaniesNeedingReview: () =>
    request<CompanyListItem[]>('/api/companies/needing-review'),

  listConflicts: () => request<Fact[]>('/api/review/conflicts'),

  resolveFact: (
    factId: number,
    payload: { chosen_value?: string | null; keep_unknown?: boolean; reviewer_note?: string },
  ) =>
    request<Fact>(`/api/facts/${factId}/resolve`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  approveCompany: (companyId: number) =>
    request<CompanyDetail>(`/api/companies/${companyId}/approve`, { method: 'POST' }),

  rejectCompany: (companyId: number) =>
    request<CompanyDetail>(`/api/companies/${companyId}/reject`, { method: 'POST' }),

  // Multi-channel drafts
  updateDraft: (
    draftId: number,
    payload: { subject?: string | null; body: string; suggested_questions?: string[] },
  ) =>
    request<OutreachDraft>(`/api/drafts/${draftId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  approveDraft: (draftId: number) =>
    request<OutreachDraft>(`/api/drafts/${draftId}/approve`, { method: 'POST' }),

  // Caller Cockpit & manual logging
  createCallNote: (
    companyId: number,
    payload: { outcome: string; notes: string; created_by?: string },
  ) =>
    request<CallNote>(`/api/companies/${companyId}/call-notes`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  logManualOutreach: (
    companyId: number,
    payload: { channel: string; event_type: string; note?: string },
  ) =>
    request<OutreachEvent>(`/api/companies/${companyId}/manual-event`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Compliance, DNC Suppression, Accuracy Audit, CRM Outbox
  listSuppression: () => request<SuppressionEntry[]>('/api/suppression'),

  addSuppression: (payload: { entity_type: string; value: string; reason: string }) =>
    request<SuppressionEntry>('/api/suppression', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  removeSuppression: (entryId: number) =>
    request<void>(`/api/suppression/${entryId}`, { method: 'DELETE' }),

  getAuditReport: () => request<AuditReport>('/api/audit/facts'),

  submitAuditVerdict: (
    factId: number,
    payload: { verdict: 'correct' | 'incorrect' | 'uncertain'; reviewer_note?: string },
  ) =>
    request<{ status: string }>(`/api/audit/facts/${factId}`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listCrmOutbox: () => request<CrmOutboxItem[]>('/api/crm/outbox'),

  exportCampaignCsvUrl: (campaignId: number) =>
    `${API_BASE}/api/campaigns/${campaignId}/export-csv`,
};

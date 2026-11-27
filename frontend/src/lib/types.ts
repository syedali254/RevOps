/** Types mirroring the FastAPI (Pydantic) response models. */

export interface CampaignSettings {
  countries: string[];
  sectors: string[];
  employee_min: number | null;
  employee_max: number | null;
  target_titles: string[];
  exclusions: string[];
  require_domain: boolean;
  value_proposition?: string;
  campaign_goal?: string;
  trigger_signals?: string[];
}

export interface IcpPreset {
  id: string;
  label: string;
  tagline: string;
  campaign_name: string;
  settings: CampaignSettings;
}

export interface Campaign {
  id: number;
  name: string;
  status: string;
  settings: CampaignSettings;
  settings_version: number;
  company_count: number;
  qualified_count?: number;
  call_ready_count?: number;
  run_count: number;
  created_at: string;
  updated_at: string;
}

export interface Person {
  id: number;
  company_id: number;
  full_name: string;
  title_as_found: string | null;
  title_normalized: string | null;
  department: string | null;
  profile_url: string | null;
  work_email: string | null;
  email_status: string;
  phone: string | null;
  phone_line_type: string | null;
  source_url: string | null;
  source_provider: string | null;
  verification_status: string;
  last_checked_at: string;
}

export interface FactEvidence {
  id: number;
  source_record_id: number | null;
  provider: string;
  source_url: string | null;
  observed_value: string;
  excerpt: string | null;
  relation: string;
  retrieved_at: string;
}

export interface ConflictingValue {
  value: string;
  provider: string;
  source_url: string | null;
  excerpt: string | null;
}

export interface Fact {
  id: number;
  company_id: number;
  field_name: string;
  field_value: string;
  status: string;
  confidence: number;
  independent_source_count: number;
  conflicting_values: ConflictingValue[];
  verified_at: string | null;
  reviewer_note: string | null;
  evidence: FactEvidence[];
}

export interface OutreachDraft {
  id: number;
  company_id: number;
  person_id: number | null;
  channel: string;
  subject: string | null;
  body: string;
  suggested_questions: string[];
  evidence_ids: number[];
  personalization_type: string;
  fallback_used: boolean;
  version: number;
  status: string;
  approved_by: string | null;
  approved_at: string | null;
  model_name: string | null;
  updated_at: string;
}

export interface OutreachEvent {
  id: number;
  company_id: number;
  channel: string;
  event_type: string;
  is_manual: boolean;
  is_dry_run: boolean;
  meta: Record<string, unknown>;
  occurred_at: string;
}

export interface CallNote {
  id: number;
  company_id: number;
  person_id: number | null;
  outcome: string;
  notes: string;
  created_by: string;
  created_at: string;
}

export interface DryRunChannelReport {
  channel: string;
  would_send: boolean;
  result: string;
  reason: string;
  dry_run: boolean;
  checks: Array<{ check: string; status: string; detail: string }>;
}

export interface ScoreBreakdown {
  total_score?: number;
  confidence?: number;
  qualification?: string;
  safety_status?: string;
  factors?: Array<{
    name: string;
    earned: number;
    max: number;
    explanation: string;
  }>;
}

export interface ResearchProfileData {
  company_summary?: string;
  who_they_sell_to?: string;
  why_now_trigger?: string;
  pain_point_hypotheses?: Array<{
    hypothesis: string;
    evidence_ids: number[];
    confidence: string;
  }>;
  connection_points?: string[];
  opening_line?: string;
  suggested_questions?: string[];
  unknowns?: string[];
  evidence_ids?: number[];
  fallback_used?: boolean;
  model_version?: string;
}

export interface Company {
  id: number;
  campaign_id: number;
  canonical_name: string;
  website_domain: string | null;
  country: string | null;
  hq_city?: string | null;
  timezone_name?: string | null;
  sector: string | null;
  description?: string | null;
  employee_min: number | null;
  employee_max: number | null;
  tech_stack?: string[];
  email_provider?: string | null;
  phone_system?: string | null;
  ats_platform?: string | null;
  open_roles_count?: number;
  record_kind: string;
  workflow_status: string;
  created_at: string;
  lead_fit_score: number | null;
  evidence_confidence: number | null;
  score_breakdown?: ScoreBreakdown;
  qualification_status: string | null;
  qualification_reason: string | null;
  safety_status?: string;
  privacy_flags?: string[];
  scoring_version?: number | null;
  scored_at?: string | null;
  approval_status: string | null;
  approved_at: string | null;
  approved_by: string | null;
  research_brief: string | null;
  research_profile?: ResearchProfileData;
  research_generated_at: string | null;
  research_model_version: string | number | null;
  is_excluded: boolean;
  exclusion_reason: string | null;
}

export interface CompanyDetail extends Company {
  sources: SourceRecord[];
  facts?: Fact[];
  people?: Person[];
  drafts?: OutreachDraft[];
  outreach_events?: OutreachEvent[];
  call_notes?: CallNote[];
  dry_run_report?: DryRunChannelReport[];
}

export interface CompanyListItem {
  id: number;
  campaign_id: number;
  canonical_name: string;
  website_domain: string | null;
  country: string | null;
  hq_city?: string | null;
  timezone_name?: string | null;
  sector: string | null;
  employee_min: number | null;
  employee_max: number | null;
  tech_stack?: string[];
  email_provider?: string | null;
  ats_platform?: string | null;
  open_roles_count?: number;
  record_kind: string;
  workflow_status: string;
  created_at: string;
  lead_fit_score: number | null;
  evidence_confidence: number | null;
  qualification_status: string | null;
  qualification_reason?: string | null;
  review_reason?: string | null;
  safety_status?: string;
  approval_status?: string | null;
  source_count?: number;
  verified_fact_count?: number;
  conflict_count?: number;
}

export interface StageEvent {
  id: number;
  stage: string;
  status: string;
  attempt: number;
  started_at: string;
  finished_at: string | null;
  error_code: string | null;
  error_message: string | null;
  details: Record<string, unknown>;
}

export interface WorkflowRun {
  id: number;
  campaign_id: number;
  campaign_name: string | null;
  company_id: number | null;
  company_name: string | null;
  run_type?: string;
  status: string;
  outcome: string | null;
  review_reason: string | null;
  error_code: string | null;
  error_message: string | null;
  is_test_run: boolean;
  progress_current?: number;
  progress_total?: number;
  paused?: boolean;
  started_at: string;
  finished_at: string | null;
  events: StageEvent[];
}

export interface SourceHealth {
  key: string;
  label: string;
  role: string;
  provider: string | null;
  status: string;
  detail: string;
}

export interface DiscoveryRun {
  id: number;
  campaign_id: number;
  campaign_name: string | null;
  status: string;
  outcome: string | null;
  review_reason: string | null;
  error_code: string | null;
  error_message: string | null;
  is_test_run: boolean;
  started_at: string;
  finished_at: string | null;
  events: StageEvent[];
  companies_discovered: number;
  companies_created: number;
  duplicates_found: number;
}

export interface SourceRecord {
  id: number;
  company_id: number | null;
  source_type: string;
  provider: string;
  source_url: string | null;
  retrieved_at: string;
  published_at: string | null;
  status: string;
  error_message: string | null;
  raw_payload: Record<string, unknown>;
}

export interface Safety {
  dry_run: boolean;
  messages_sent: number;
  send_implemented: boolean;
  banner: string;
  detail: string;
}

export interface OverviewCounts {
  campaigns: number;
  companies: number;
  test_companies: number;
  retrieved_companies: number;
  qualified_companies?: number;
  needs_review_companies?: number;
  approved_companies?: number;
  call_ready_companies?: number;
  blocked_companies?: number;
  runs: number;
  runs_by_status: Record<string, number>;
}

export interface UsageSummary {
  ai_calls_total: number;
  ai_calls_cached: number;
  ai_tokens_total: number;
  current_tier_cost_usd: number;
  projected_scale_cost_usd: number;
  avg_latency_ms: number;
  http_cache: {
    active_entries: number;
    by_provider: Record<string, number>;
  };
}

export interface Overview {
  generated_at: string;
  counts: OverviewCounts;
  safety: Safety;
  sources: SourceHealth[];
  recent_runs: WorkflowRun[];
  next_actions: string[];
  usage?: UsageSummary;
}

export interface Health {
  status: string;
  app: string;
  version: string;
  time: string;
  database: string;
  safety: Safety;
  connectors: Record<string, string>;
  ai: { provider: string | null; model?: string | null; status: string };
}

export interface SuppressionEntry {
  id: number;
  entity_type: string;
  normalized_value: string;
  reason: string;
  source: string;
  created_at: string;
}

export interface AuditFactItem {
  fact_id: number;
  company_id: number;
  company_name: string;
  field_name: string;
  field_value: string;
  status: string;
  independent_source_count: number;
  sources: Array<{ provider: string; source_url: string | null; excerpt: string | null }>;
  verdict: 'correct' | 'incorrect' | 'uncertain' | null;
  reviewer_note: string | null;
  reviewed_at: string | null;
}

export interface AuditReport {
  target_accuracy_pct: number;
  reviewed_count: number;
  correct_count: number;
  incorrect_count: number;
  uncertain_count: number;
  measured_accuracy_pct: number | null;
  items: AuditFactItem[];
}

export interface CrmOutboxItem {
  id: number;
  company_id: number;
  crm_target: string;
  event_type: string;
  payload: Record<string, unknown>;
  status: string;
  attempts: number;
  last_error: string | null;
  created_at: string;
}

export interface CampaignCreatePayload {
  name: string;
  settings: CampaignSettings;
}

export interface CompanyCreatePayload {
  canonical_name: string;
  website_domain?: string | null;
  country?: string | null;
  sector?: string | null;
  employee_min?: number | null;
  employee_max?: number | null;
}

export interface RunCreatePayload {
  campaign_id: number;
  company_id?: number | null;
  company?: CompanyCreatePayload | null;
  fail_at?: 'start' | 'find' | 'merge' | 'evaluate' | null;
}

export interface DiscoveryRunCreatePayload {
  campaign_id: number;
  max_results?: number | null;
  fail_at?: 'start' | 'find' | 'merge' | 'evaluate' | null;
}

export interface ManualEventPayload {
  stage: string;
  status?: string;
  message?: string;
  details?: Record<string, unknown>;
}

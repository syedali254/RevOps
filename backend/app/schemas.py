"""Pydantic request/response models — the typed API boundary."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


# --- campaigns -------------------------------------------------------------


class CampaignSettings(BaseModel):
    """Immutable settings snapshot stored with the campaign."""

    countries: list[str] = Field(default_factory=lambda: ["United States"])
    sectors: list[str] = Field(default_factory=lambda: ["software", "IT services", "data"])
    employee_min: int | None = 20
    employee_max: int | None = 200
    target_titles: list[str] = Field(
        default_factory=lambda: ["Founder", "CEO", "Head of Operations", "Head of IT"]
    )
    exclusions: list[str] = Field(default_factory=list)
    require_domain: bool = True
    value_proposition: str = ""
    campaign_goal: str = "Book a 15-minute discovery call"
    trigger_signals: list[str] = Field(default_factory=list)


class CampaignCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    settings: CampaignSettings = Field(default_factory=CampaignSettings)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Campaign name must not be empty")
        return cleaned


class CampaignOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    status: str
    settings: dict[str, Any]
    settings_version: int
    company_count: int = 0
    qualified_count: int = 0
    call_ready_count: int = 0
    run_count: int = 0
    created_at: datetime
    updated_at: datetime


class PipelineLaunchRequest(BaseModel):
    max_results: int = Field(default=10, ge=1, le=50)
    auto_enrich: bool = True


# --- companies & intelligence ----------------------------------------------


class CompanyCreate(BaseModel):
    canonical_name: str = Field(min_length=1, max_length=300)
    website_domain: str | None = None
    country: str | None = None
    sector: str | None = None
    employee_min: int | None = None
    employee_max: int | None = None

    @field_validator("canonical_name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Company name must not be empty")
        return cleaned

    @field_validator("website_domain")
    @classmethod
    def clean_domain(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        cleaned = cleaned.removeprefix("https://").removeprefix("http://")
        cleaned = cleaned.split("/")[0]
        return cleaned or None


class PersonOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    full_name: str
    title_as_found: str | None = None
    title_normalized: str | None = None
    department: str | None = None
    profile_url: str | None = None
    work_email: str | None = None
    email_status: str = "unknown"
    phone: str | None = None
    phone_line_type: str | None = None
    source_url: str | None = None
    source_provider: str | None = None
    verification_status: str = "supported"
    last_checked_at: datetime


class FactEvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_record_id: int | None = None
    provider: str
    source_url: str | None = None
    observed_value: str
    excerpt: str | None = None
    relation: str = "supports"
    retrieved_at: datetime


class FactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    field_name: str
    field_value: str
    status: str
    confidence: int
    independent_source_count: int
    conflicting_values: list[dict[str, Any]] = Field(default_factory=list)
    verified_at: datetime | None = None
    reviewer_note: str | None = None
    evidence: list[FactEvidenceOut] = Field(default_factory=list)


class FactResolveRequest(BaseModel):
    chosen_value: str | None = None
    keep_unknown: bool = False
    reviewer_note: str = "Resolved by reviewer"


class OutreachDraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    person_id: int | None = None
    channel: str
    subject: str | None = None
    body: str
    suggested_questions: list[str] = Field(default_factory=list)
    evidence_ids: list[int] = Field(default_factory=list)
    personalization_type: str = "company_level"
    fallback_used: bool = True
    version: int = 1
    status: str = "draft"
    approved_by: str | None = None
    approved_at: datetime | None = None
    model_name: str | None = None
    updated_at: datetime


class DraftUpdateRequest(BaseModel):
    subject: str | None = None
    body: str = Field(min_length=5)
    suggested_questions: list[str] | None = None


class OutreachEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    channel: str
    event_type: str
    is_manual: bool
    is_dry_run: bool
    meta: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime


class CallNoteCreate(BaseModel):
    outcome: Literal[
        "connected_interested",
        "connected_follow_up",
        "left_voicemail",
        "no_answer",
        "wrong_person_referral",
        "not_interested",
        "do_not_contact",
    ]
    notes: str = ""
    created_by: str = "SDR"
    person_id: int | None = None


class CallNoteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    person_id: int | None = None
    outcome: str
    notes: str
    created_by: str
    created_at: datetime


class ManualOutreachLogRequest(BaseModel):
    channel: Literal["email", "linkedin", "social", "website_form", "phone"]
    event_type: Literal["manual_sent", "manual_reply_logged", "manual_connection_accepted", "opt_out"]
    note: str = ""


class CompanyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    campaign_id: int
    canonical_name: str
    website_domain: str | None
    country: str | None
    hq_city: str | None = None
    timezone_name: str | None = None
    sector: str | None
    description: str | None = None
    employee_min: int | None
    employee_max: int | None
    tech_stack: list[str] = Field(default_factory=list)
    email_provider: str | None = None
    phone_system: str | None = None
    ats_platform: str | None = None
    open_roles_count: int = 0
    record_kind: str
    workflow_status: str
    created_at: datetime
    lead_fit_score: int | None = None
    evidence_confidence: int | None = None
    score_breakdown: dict[str, Any] = Field(default_factory=dict)
    qualification_status: str | None = None
    qualification_reason: str | None = None
    safety_status: str = "pending"
    privacy_flags: list[str] = Field(default_factory=list)
    approval_status: str | None = None
    approved_at: datetime | None = None
    approved_by: str | None = None
    research_brief: str | None = None
    research_profile: dict[str, Any] = Field(default_factory=dict)
    research_generated_at: datetime | None = None
    research_model_version: str | None = None
    is_excluded: bool = False
    exclusion_reason: str | None = None


class CompanyListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    campaign_id: int
    canonical_name: str
    website_domain: str | None
    country: str | None
    hq_city: str | None = None
    timezone_name: str | None = None
    sector: str | None
    employee_min: int | None
    employee_max: int | None
    tech_stack: list[str] = Field(default_factory=list)
    email_provider: str | None = None
    ats_platform: str | None = None
    open_roles_count: int = 0
    record_kind: str
    workflow_status: str
    created_at: datetime
    lead_fit_score: int | None = None
    evidence_confidence: int | None = None
    qualification_status: str | None = None
    qualification_reason: str | None = None
    review_reason: str | None = None
    safety_status: str = "pending"
    approval_status: str | None = None
    source_count: int = 0
    verified_fact_count: int = 0
    conflict_count: int = 0


class SourceRecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int | None
    source_type: str
    provider: str
    source_url: str | None
    retrieved_at: datetime
    published_at: datetime | None
    status: str
    error_message: str | None
    raw_payload: Any = Field(default_factory=dict)


class CompanyDetail(CompanyOut):
    sources: list[SourceRecordOut] = Field(default_factory=list)
    facts: list[FactOut] = Field(default_factory=list)
    people: list[PersonOut] = Field(default_factory=list)
    drafts: list[OutreachDraftOut] = Field(default_factory=list)
    outreach_events: list[OutreachEventOut] = Field(default_factory=list)
    call_notes: list[CallNoteOut] = Field(default_factory=list)
    dry_run_report: list[dict[str, Any]] = Field(default_factory=list)


# --- suppression, audit, crm -----------------------------------------------


class SuppressionCreate(BaseModel):
    entity_type: Literal["domain", "email", "phone", "company"]
    value: str = Field(min_length=2, max_length=300)
    reason: str = "Manual Do-Not-Contact suppression"


class SuppressionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    entity_type: str
    normalized_value: str
    reason: str
    source: str
    created_at: datetime


class AuditVerdictRequest(BaseModel):
    verdict: Literal["correct", "incorrect", "uncertain"]
    reviewer_note: str = ""
    reviewed_by: str = "Reviewer"


class CrmOutboxOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    crm_target: str
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    status: str
    attempts: int
    last_error: str | None = None
    created_at: datetime


# --- workflow runs ---------------------------------------------------------


class RunCreate(BaseModel):
    campaign_id: int
    company_id: int | None = None
    company: CompanyCreate | None = None
    fail_at: Literal["start", "find", "merge", "evaluate"] | None = None

    @model_validator(mode="after")
    def require_company_ref(self) -> "RunCreate":
        if self.company is None and self.company_id is None:
            raise ValueError("Provide either 'company_id' or a new 'company' definition")
        return self


class DiscoveryRunCreate(BaseModel):
    campaign_id: int
    max_results: int | None = None
    fail_at: Literal["start", "find", "merge", "evaluate"] | None = None


class StageEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    stage: str
    status: str
    attempt: int
    started_at: datetime
    finished_at: datetime | None
    error_code: str | None
    error_message: str | None
    details: dict[str, Any] = Field(default_factory=dict)


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    campaign_id: int
    campaign_name: str | None = None
    company_id: int | None
    company_name: str | None = None
    run_type: str = "qualification"
    status: str
    outcome: str | None
    review_reason: str | None
    error_code: str | None
    error_message: str | None
    is_test_run: bool
    progress_current: int = 0
    progress_total: int = 0
    paused: bool = False
    started_at: datetime
    finished_at: datetime | None
    events: list[StageEventOut] = Field(default_factory=list)


class DiscoveryRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    campaign_id: int
    campaign_name: str | None = None
    run_type: str = "discovery"
    status: str
    outcome: str | None
    review_reason: str | None
    error_code: str | None
    error_message: str | None
    is_test_run: bool
    started_at: datetime
    finished_at: datetime | None
    events: list[StageEventOut] = Field(default_factory=list)
    companies_discovered: int = 0
    companies_created: int = 0
    duplicates_found: int = 0


# --- overview --------------------------------------------------------------


class SourceHealth(BaseModel):
    key: str
    label: str
    role: str
    provider: str | None
    status: str = "not_configured"
    detail: str


class SafetyOut(BaseModel):
    dry_run: bool
    messages_sent: int
    send_implemented: bool
    banner: str
    detail: str


class OverviewCounts(BaseModel):
    campaigns: int
    companies: int
    test_companies: int
    retrieved_companies: int
    qualified_companies: int = 0
    needs_review_companies: int = 0
    approved_companies: int = 0
    call_ready_companies: int = 0
    blocked_companies: int = 0
    runs: int
    runs_by_status: dict[str, int]


class OverviewOut(BaseModel):
    generated_at: datetime
    counts: OverviewCounts
    safety: SafetyOut
    sources: list[SourceHealth]
    recent_runs: list[RunOut]
    next_actions: list[str]
    usage: dict[str, Any] = Field(default_factory=dict)


SourceRecordOut.model_rebuild()
RunOut.model_rebuild()
DiscoveryRunOut.model_rebuild()
StageEventOut.model_rebuild()
CompanyDetail.model_rebuild()

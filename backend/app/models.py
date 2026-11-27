"""SQLAlchemy models — single source of truth for the B2B Lead Engine.

PostgreSQL-compatible relational schema running on SQLite locally:
- campaigns, companies, people
- source_records, facts, fact_evidence (2-source corroboration + conflict tracking)
- outreach_drafts, outreach_events, call_notes
- suppression_list (global cross-channel DNC)
- workflow_runs, stage_events (LangGraph audit log)
- http_cache, ai_usage, audit_samples, crm_outbox
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="draft", nullable=False)
    # Immutable settings snapshot for this campaign (sector, country, size, titles, value_prop...)
    settings_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    settings_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    companies: Mapped[list["Company"]] = relationship(
        back_populates="campaign", cascade="all, delete-orphan"
    )
    runs: Mapped[list["WorkflowRun"]] = relationship(
        back_populates="campaign", cascade="all, delete-orphan"
    )

    @property
    def settings(self) -> dict:
        try:
            return json.loads(self.settings_json or "{}")
        except json.JSONDecodeError:
            return {}


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    canonical_name: Mapped[str] = mapped_column(String(300), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    website_domain: Mapped[str | None] = mapped_column(String(300), nullable=True, index=True)
    country: Mapped[str | None] = mapped_column(String(120), nullable=True)
    hq_city: Mapped[str | None] = mapped_column(String(160), nullable=True)
    timezone_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    sector: Mapped[str | None] = mapped_column(String(200), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    employee_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    employee_max: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Technology & operational signals (JSON lists / strings derived from DNS, HTML, ATS)
    tech_stack_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    email_provider: Mapped[str | None] = mapped_column(String(120), nullable=True)
    phone_system: Mapped[str | None] = mapped_column(String(120), nullable=True)
    ats_platform: Mapped[str | None] = mapped_column(String(80), nullable=True)
    open_roles_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Record origin & workflow state
    # "test_seed" = clearly marked test record entered by a user.
    # "retrieved" = produced by a real source connector.
    record_kind: Mapped[str] = mapped_column(String(40), default="test_seed", nullable=False)
    workflow_status: Mapped[str] = mapped_column(String(40), default="discovered", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    # Scoring and qualification (kept separate from evidence confidence & safety status)
    lead_fit_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_confidence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    score_breakdown_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    qualification_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    qualification_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    safety_status: Mapped[str] = mapped_column(String(40), default="pending", nullable=False)
    privacy_flags_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    scoring_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Human approval
    approval_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Research brief (markdown + structured JSON)
    research_brief: Mapped[str | None] = mapped_column(Text, nullable=True)
    research_profile_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    research_generated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    research_model_version: Mapped[str | None] = mapped_column(String(80), nullable=True)

    # Safety / Hard exclusions
    is_excluded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    exclusion_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    campaign: Mapped[Campaign] = relationship(back_populates="companies")
    source_records: Mapped[list["SourceRecord"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    people: Mapped[list["Person"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    facts: Mapped[list["Fact"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    drafts: Mapped[list["OutreachDraft"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    outreach_events: Mapped[list["OutreachEvent"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    call_notes: Mapped[list["CallNote"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )

    @property
    def tech_stack(self) -> list[str]:
        try:
            data = json.loads(self.tech_stack_json or "[]")
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []

    @property
    def score_breakdown(self) -> dict:
        try:
            data = json.loads(self.score_breakdown_json or "{}")
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    @property
    def research_profile(self) -> dict:
        try:
            data = json.loads(self.research_profile_json or "{}")
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    @property
    def privacy_flags(self) -> list[str]:
        try:
            data = json.loads(self.privacy_flags_json or "[]")
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []


class Person(Base):
    """Publicly evidenced decision maker or contact at a company."""

    __tablename__ = "people"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    title_as_found: Mapped[str | None] = mapped_column(String(200), nullable=True)
    title_normalized: Mapped[str | None] = mapped_column(String(120), nullable=True)
    department: Mapped[str | None] = mapped_column(String(120), nullable=True)
    profile_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    work_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    email_status: Mapped[str] = mapped_column(String(40), default="unknown", nullable=False)
    phone: Mapped[str | None] = mapped_column(String(60), nullable=True)
    phone_line_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    source_provider: Mapped[str | None] = mapped_column(String(80), nullable=True)
    verification_status: Mapped[str] = mapped_column(
        String(40), default="supported", nullable=False
    )
    last_checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    company: Mapped[Company] = relationship(back_populates="people")


class SourceRecord(Base):
    """One retrieved (or explicitly attempted) source observation."""

    __tablename__ = "source_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int | None] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=True, index=True
    )
    person_id: Mapped[int | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL"), nullable=True
    )
    source_type: Mapped[str] = mapped_column(String(60), nullable=False)
    provider: Mapped[str] = mapped_column(String(60), nullable=False, default="manual")
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    raw_payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # success_with_results | success_empty | not_configured | unsupported | failed
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="success_empty")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    company: Mapped[Company | None] = relationship(back_populates="source_records")


class Fact(Base):
    """Structured claim about a company with explicit verification & conflict state."""

    __tablename__ = "facts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    field_name: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    field_value: Mapped[str] = mapped_column(Text, nullable=False)
    # verified | supported | conflicting | unverified | stale
    status: Mapped[str] = mapped_column(String(40), default="supported", nullable=False)
    confidence: Mapped[int] = mapped_column(Integer, default=50, nullable=False)
    independent_source_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    conflicting_values_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewer_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    company: Mapped[Company] = relationship(back_populates="facts")
    evidence: Mapped[list["FactEvidence"]] = relationship(
        back_populates="fact", cascade="all, delete-orphan"
    )

    @property
    def conflicting_values(self) -> list[dict]:
        try:
            data = json.loads(self.conflicting_values_json or "[]")
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []


class FactEvidence(Base):
    """Links a specific Fact to one or more SourceRecords with excerpts."""

    __tablename__ = "fact_evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fact_id: Mapped[int] = mapped_column(
        ForeignKey("facts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_record_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_records.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String(60), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    observed_value: Mapped[str] = mapped_column(Text, nullable=False)
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    relation: Mapped[str] = mapped_column(String(20), default="supports", nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    fact: Mapped[Fact] = relationship(back_populates="evidence")


class OutreachDraft(Base):
    """Versioned, evidence-cited outreach draft per channel. Never sends live."""

    __tablename__ = "outreach_drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    person_id: Mapped[int | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL"), nullable=True
    )
    channel: Mapped[str] = mapped_column(String(40), nullable=False)  # email | linkedin | phone | website_form | sms
    subject: Mapped[str | None] = mapped_column(String(240), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    suggested_questions_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    personalization_type: Mapped[str] = mapped_column(
        String(40), default="company_level", nullable=False
    )
    fallback_used: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # draft | approved | rejected
    status: Mapped[str] = mapped_column(String(40), default="draft", nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    company: Mapped[Company] = relationship(back_populates="drafts")

    @property
    def evidence_ids(self) -> list[int]:
        try:
            data = json.loads(self.evidence_ids_json or "[]")
            return [int(x) for x in data if str(x).isdigit()]
        except json.JSONDecodeError:
            return []

    @property
    def suggested_questions(self) -> list[str]:
        try:
            data = json.loads(self.suggested_questions_json or "[]")
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []


class SuppressionEntry(Base):
    """Global Do-Not-Contact / suppression table enforced across every channel."""

    __tablename__ = "suppression_list"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)  # domain | email | phone | company
    normalized_value: Mapped[str] = mapped_column(String(320), nullable=False, unique=True, index=True)
    reason: Mapped[str] = mapped_column(String(240), nullable=False, default="Manual suppression")
    source: Mapped[str] = mapped_column(String(80), nullable=False, default="user_dnc")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OutreachEvent(Base):
    """Honest activity timeline (drafts, approvals, dry-run checks, manual logs)."""

    __tablename__ = "outreach_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    person_id: Mapped[int | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL"), nullable=True
    )
    channel: Mapped[str] = mapped_column(String(40), nullable=False)
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    is_manual: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_dry_run: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    company: Mapped[Company] = relationship(back_populates="outreach_events")

    @property
    def meta(self) -> dict:
        try:
            return json.loads(self.metadata_json or "{}")
        except json.JSONDecodeError:
            return {}


class CallNote(Base):
    """Caller outcome & pre/post-call notes saved directly from the Caller Cockpit."""

    __tablename__ = "call_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    person_id: Mapped[int | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL"), nullable=True
    )
    outcome: Mapped[str] = mapped_column(String(60), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by: Mapped[str] = mapped_column(String(100), nullable=False, default="SDR")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    company: Mapped[Company] = relationship(back_populates="call_notes")


class HttpCache(Base):
    """SQLite TTL response cache protecting free API quotas & making demos instant."""

    __tablename__ = "http_cache"

    cache_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    provider: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    status_code: Mapped[int] = mapped_column(Integer, default=200, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class AiUsageLog(Base):
    """Per-call LLM token, latency, and cost telemetry."""

    __tablename__ = "ai_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int | None] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True
    )
    provider: Mapped[str] = mapped_column(String(40), nullable=False, default="groq")
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    operation_type: Mapped[str] = mapped_column(String(40), nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cached: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditSample(Base):
    """Manual accuracy audit verdicts for the 90% verified-fact acceptance test."""

    __tablename__ = "audit_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fact_id: Mapped[int] = mapped_column(
        ForeignKey("facts.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    verdict: Mapped[str] = mapped_column(String(20), nullable=False)  # correct | incorrect | uncertain
    reviewer_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[str] = mapped_column(String(100), nullable=False, default="Reviewer")
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CrmOutboxItem(Base):
    """Local CRM sync outbox queue (GoHighLevel-ready adapter; no live push without creds)."""

    __tablename__ = "crm_outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    crm_target: Mapped[str] = mapped_column(String(60), nullable=False, default="gohighlevel_stub")
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="queued_unconfigured")
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    company_id: Mapped[int | None] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # "discovery" | "qualification" | "enrichment" | "full_pipeline"
    run_type: Mapped[str] = mapped_column(String(40), default="qualification", nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="running", nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(40), nullable=True)
    review_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_test_run: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    progress_current: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    progress_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    campaign: Mapped[Campaign] = relationship(back_populates="runs")
    company: Mapped["Company | None"] = relationship(foreign_keys=[company_id])
    events: Mapped[list["StageEvent"]] = relationship(
        back_populates="run", order_by="StageEvent.id", cascade="all, delete-orphan"
    )


class StageEvent(Base):
    __tablename__ = "stage_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage: Mapped[str] = mapped_column(String(60), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="ok")
    attempt: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    details_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    run: Mapped[WorkflowRun] = relationship(back_populates="events")

    @property
    def details(self) -> dict:
        try:
            return json.loads(self.details_json or "{}")
        except json.JSONDecodeError:
            return {}

"""FastAPI application — the HTTP & real-time SSE boundary between React and the backend."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import schemas
from .cache import cache_stats
from .config import get_settings
from .db import get_db, init_db
from .events_bus import get_event_bus
from .graph import run_workflow
from .models import (
    AiUsageLog,
    AuditSample,
    CallNote,
    Campaign,
    Company,
    CrmOutboxItem,
    Fact,
    OutreachDraft,
    OutreachEvent,
    Person,
    SourceRecord,
    StageEvent,
    SuppressionEntry,
    WorkflowRun,
    utcnow,
)
from .pipeline_runner import execute_full_campaign_pipeline
from .presets import ICP_PRESETS
from .research import generate_and_persist_research_and_drafts
from .safety import (
    Channel,
    describe_safety,
    evaluate_outreach,
    normalize_suppression_value,
)
from .scoring import score_company

settings = get_settings()

# Keep references to background tasks so they are not garbage-collected mid-run
_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    try:
        get_event_bus().bind_loop(asyncio.get_running_loop())
    except RuntimeError:
        pass
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description=(
        "Enterprise B2B Account Intelligence & Pre-Call Workbench. "
        "Dry-run only: this API can never transmit a live message to a real person."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin, "http://localhost:5173"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_sources_health() -> list[schemas.SourceHealth]:
    """Dynamically report live status of all free & key-backed source connectors."""
    tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
    exa_key = os.getenv("EXA_API_KEY", "").strip()
    gnews_key = os.getenv("GNEWS_API_KEY", "").strip()
    brave_key = os.getenv("BRAVE_API_KEY", "").strip()
    opencorp_key = os.getenv("OPENCORPORATES_API_KEY", "").strip()
    in_test_fixture_env = not (tavily_key or exa_key or gnews_key or brave_key or opencorp_key)

    web_search_configured = bool(tavily_key or exa_key or brave_key)

    return [
        schemas.SourceHealth(
            key="web_search",
            label="Entity-Filtered Web Search",
            role="discovery",
            provider="Tavily + Exa Neural" if (tavily_key and exa_key) else ("Tavily" if tavily_key else ("Exa" if exa_key else "Brave")),
            status="configured" if web_search_configured else "not_configured",
            detail="ICP footprint queries with 150+ aggregator/listicle exclusions & 6h SQLite cache."
            if web_search_configured
            else "Add TAVILY_API_KEY or EXA_API_KEY in .env (1,000 free/mo).",
        ),
        schemas.SourceHealth(
            key="company_website",
            label="Website + DNS / MX / RDAP Tech Stack",
            role="enrichment",
            provider="Direct HTTP + dnspython + RDAP",
            status="not_configured" if in_test_fixture_env else "configured",
            detail="robots.txt-aware crawler, MX/SPF/DMARC security & SaaS/phone fingerprinting, RDAP domain age."
            if not in_test_fixture_env
            else "Fixture fallback.",
        ),
        schemas.SourceHealth(
            key="job_postings",
            label="5-ATS Job Boards & Hiring Feeds",
            role="both",
            provider="Greenhouse · Lever · Ashby · Workable · HN · Remotive",
            status="not_configured" if in_test_fixture_env else "configured",
            detail="Zero-auth public ATS JSON APIs + live hiring feeds (auto-detected from /careers pages)."
            if not in_test_fixture_env
            else "Disabled in fixture mode.",
        ),
        schemas.SourceHealth(
            key="news_funding",
            label="Real-Time Press & Funding RSS",
            role="enrichment",
            provider="Google News RSS" + (" + GNews" if gnews_key else ""),
            status="configured" if (gnews_key or not in_test_fixture_env) else "not_configured",
            detail="Zero-delay entity-disambiguated news, launches & funding announcements."
            if (gnews_key or not in_test_fixture_env)
            else "Requires live mode or GNEWS_API_KEY in .env.",
        ),
        schemas.SourceHealth(
            key="open_datasets",
            label="Open Datasets & Registries",
            role="both",
            provider="YC Open Dataset · Wikidata · GLEIF LEI · SEC EDGAR",
            status="not_configured" if in_test_fixture_env else "configured",
            detail="Free zero-auth B2B startup directory, CC0 knowledge graph, GLEIF LEI verification & SEC filings."
            if not in_test_fixture_env
            else "Fixture fallback.",
        ),
    ]


# --- helpers ---------------------------------------------------------------


def _run_to_out(run: WorkflowRun, include_events: bool = True) -> schemas.RunOut:
    return schemas.RunOut(
        id=run.id,
        campaign_id=run.campaign_id,
        campaign_name=run.campaign.name if run.campaign else None,
        company_id=run.company_id,
        company_name=run.company.canonical_name if run.company else None,
        run_type=run.run_type,
        status=run.status,
        outcome=run.outcome,
        review_reason=run.review_reason,
        error_code=run.error_code,
        error_message=run.error_message,
        is_test_run=run.is_test_run,
        progress_current=run.progress_current or 0,
        progress_total=run.progress_total or 0,
        paused=bool(run.paused),
        started_at=run.started_at,
        finished_at=run.finished_at,
        events=[
            schemas.StageEventOut(
                id=e.id,
                stage=e.stage,
                status=e.status,
                attempt=e.attempt,
                started_at=e.started_at,
                finished_at=e.finished_at,
                error_code=e.error_code,
                error_message=e.error_message,
                details=e.details,
            )
            for e in (run.events if include_events else [])
        ],
    )


def _campaign_out(db: Session, campaign: Campaign) -> schemas.CampaignOut:
    company_count = db.scalar(select(func.count()).select_from(Company).where(Company.campaign_id == campaign.id)) or 0
    qualified_count = db.scalar(
        select(func.count())
        .select_from(Company)
        .where(Company.campaign_id == campaign.id, Company.qualification_status == "qualified")
    ) or 0
    call_ready_count = db.scalar(
        select(func.count())
        .select_from(Company)
        .where(Company.campaign_id == campaign.id, Company.workflow_status == "call_ready")
    ) or 0
    run_count = db.scalar(select(func.count()).select_from(WorkflowRun).where(WorkflowRun.campaign_id == campaign.id)) or 0
    return schemas.CampaignOut(
        id=campaign.id,
        name=campaign.name,
        status=campaign.status,
        settings=campaign.settings,
        settings_version=campaign.settings_version,
        company_count=company_count,
        qualified_count=qualified_count,
        call_ready_count=call_ready_count,
        run_count=run_count,
        created_at=campaign.created_at,
        updated_at=campaign.updated_at,
    )


def _company_list_item(db: Session, c: Company) -> schemas.CompanyListItem:
    src_cnt = db.scalar(
        select(func.count())
        .select_from(SourceRecord)
        .where(SourceRecord.company_id == c.id, SourceRecord.status == "success_with_results")
    ) or 0
    ver_cnt = db.scalar(
        select(func.count()).select_from(Fact).where(Fact.company_id == c.id, Fact.status == "verified")
    ) or 0
    conf_cnt = db.scalar(
        select(func.count()).select_from(Fact).where(Fact.company_id == c.id, Fact.status == "conflicting")
    ) or 0

    review_reason = c.qualification_reason
    if conf_cnt > 0 and (not review_reason or "conflict" not in review_reason.lower()):
        review_reason = f"{conf_cnt} conflicting fact(s) across sources"

    return schemas.CompanyListItem(
        id=c.id,
        campaign_id=c.campaign_id,
        canonical_name=c.canonical_name,
        website_domain=c.website_domain,
        country=c.country,
        hq_city=c.hq_city,
        timezone_name=c.timezone_name,
        sector=c.sector,
        employee_min=c.employee_min,
        employee_max=c.employee_max,
        tech_stack=c.tech_stack,
        email_provider=c.email_provider,
        ats_platform=c.ats_platform,
        open_roles_count=c.open_roles_count or 0,
        record_kind=c.record_kind,
        workflow_status=c.workflow_status,
        created_at=c.created_at,
        lead_fit_score=c.lead_fit_score,
        evidence_confidence=c.evidence_confidence,
        qualification_status=c.qualification_status,
        qualification_reason=c.qualification_reason,
        review_reason=review_reason,
        safety_status=c.safety_status,
        approval_status=c.approval_status,
        source_count=src_cnt,
        verified_fact_count=ver_cnt,
        conflict_count=conf_cnt,
    )


def _build_dry_run_report(company: Company) -> list[dict[str, Any]]:
    approved = company.approval_status == "approved"
    report = []
    for ch in (Channel.EMAIL, Channel.LINKEDIN, Channel.WEBSITE_FORM, Channel.SMS):
        dec = evaluate_outreach(
            ch,
            approved=approved,
            domain=company.website_domain,
            company_name=company.canonical_name,
        )
        report.append({
            "channel": dec.channel,
            "would_send": dec.would_send,
            "result": dec.result,
            "reason": dec.reason,
            "dry_run": dec.dry_run,
            "checks": dec.checks,
        })
    return report


def _queue_crm_outbox(db: Session, company: Company, event_type: str, extra: dict[str, Any] | None = None) -> None:
    payload = {
        "company_id": company.id,
        "canonical_name": company.canonical_name,
        "website_domain": company.website_domain,
        "country": company.country,
        "hq_city": company.hq_city,
        "sector": company.sector,
        "lead_fit_score": company.lead_fit_score,
        "evidence_confidence": company.evidence_confidence,
        "approval_status": company.approval_status,
        "safety_status": company.safety_status,
        "event_type": event_type,
        **(extra or {}),
    }
    db.add(
        CrmOutboxItem(
            company_id=company.id,
            crm_target="gohighlevel_adapter",
            event_type=event_type,
            payload_json=json.dumps(payload, default=str, ensure_ascii=False),
            status="queued_unconfigured",
        )
    )


def _usage_summary(db: Session) -> dict[str, Any]:
    rows = db.scalars(select(AiUsageLog)).all()
    total_calls = len(rows)
    cached_calls = sum(1 for r in rows if r.cached)
    total_tokens = sum(r.total_tokens for r in rows)
    est_prod_cost = round(sum(r.estimated_cost_usd for r in rows), 5)
    avg_latency = round(sum(r.latency_ms for r in rows if not r.cached) / max(1, total_calls - cached_calls))
    return {
        "ai_calls_total": total_calls,
        "ai_calls_cached": cached_calls,
        "ai_tokens_total": total_tokens,
        "current_tier_cost_usd": 0.0,
        "projected_scale_cost_usd": est_prod_cost,
        "avg_latency_ms": avg_latency,
        "http_cache": cache_stats(),
    }


# --- system & presets routes -----------------------------------------------


@app.get("/api/presets")
def list_presets() -> list[dict[str, Any]]:
    """Return 1-click industry & offer ICP presets for rapid campaign launch."""
    return ICP_PRESETS


@app.get("/api/health")
def health() -> dict[str, Any]:
    source_health_list = get_sources_health()
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": "1.0.0",
        "time": datetime.now(timezone.utc).isoformat(),
        "database": settings.database_url,
        "safety": describe_safety(),
        "connectors": {s.key: s.status for s in source_health_list},
        "ai": {
            "provider": "Groq Multi-Model Pool" if groq_key else None,
            "model": os.getenv("GROQ_MODEL", "openai/gpt-oss-120b") if groq_key else None,
            "status": "configured" if groq_key else "not_configured",
        },
        "cache": cache_stats(),
    }


@app.get("/api/safety")
def safety() -> schemas.SafetyOut:
    return schemas.SafetyOut(**describe_safety())


@app.get("/api/safety/evaluate")
def safety_evaluate(
    channel: str,
    approved: bool = False,
    domain: str | None = None,
    company_name: str | None = None,
) -> dict[str, Any]:
    """Dry-run verdict for a channel. Sends nothing."""
    try:
        decision = evaluate_outreach(channel, approved=approved, domain=domain, company_name=company_name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return decision.__dict__


@app.get("/api/sources")
def sources() -> list[schemas.SourceHealth]:
    return get_sources_health()


@app.get("/api/usage/summary")
def usage_summary(db: Session = Depends(get_db)) -> dict[str, Any]:
    return _usage_summary(db)


# --- campaigns -------------------------------------------------------------


@app.get("/api/campaigns", response_model=list[schemas.CampaignOut])
def list_campaigns(db: Session = Depends(get_db)) -> list[schemas.CampaignOut]:
    rows = db.scalars(select(Campaign).order_by(Campaign.id.desc())).all()
    return [_campaign_out(db, c) for c in rows]


@app.post("/api/campaigns", response_model=schemas.CampaignOut, status_code=201)
def create_campaign(payload: schemas.CampaignCreate, db: Session = Depends(get_db)) -> schemas.CampaignOut:
    campaign = Campaign(
        name=payload.name,
        status="draft",
        settings_json=json.dumps(payload.settings.model_dump(), ensure_ascii=False),
        settings_version=1,
    )
    db.add(campaign)
    db.commit()
    db.refresh(campaign)
    return _campaign_out(db, campaign)


@app.get("/api/campaigns/{campaign_id}", response_model=schemas.CampaignOut)
def get_campaign(campaign_id: int, db: Session = Depends(get_db)) -> schemas.CampaignOut:
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return _campaign_out(db, campaign)


@app.delete("/api/campaigns/{campaign_id}", status_code=204)
def delete_campaign(campaign_id: int, db: Session = Depends(get_db)) -> None:
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    db.delete(campaign)
    db.commit()


@app.post("/api/campaigns/{campaign_id}/launch", response_model=schemas.RunOut, status_code=201)
async def launch_full_pipeline(
    campaign_id: int,
    payload: schemas.PipelineLaunchRequest,
    db: Session = Depends(get_db),
) -> schemas.RunOut:
    """1-click real-time autonomous pipeline: Discover -> Enrich -> Verify -> Score -> Groq Brief & Drafts."""
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")

    run = WorkflowRun(
        campaign_id=campaign.id,
        company_id=None,
        run_type="full_pipeline",
        status="running",
        is_test_run=False,
        progress_current=0,
        progress_total=payload.max_results,
        started_at=utcnow(),
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    task = asyncio.create_task(
        execute_full_campaign_pipeline(
            parent_run_id=run.id,
            campaign_id=campaign.id,
            max_results=payload.max_results,
            auto_enrich=payload.auto_enrich,
        )
    )
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)

    return _run_to_out(run)


# --- real-time SSE streaming -----------------------------------------------


@app.get("/api/runs/{run_id}/stream")
async def stream_run_events(run_id: int):
    """Server-Sent Events stream for real-time workflow progression."""
    bus = get_event_bus()
    queue = bus.subscribe_run(run_id)

    async def _gen():
        try:
            yield f"data: {json.dumps({'type': 'connected', 'run_id': run_id})}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {msg}\n\n"
                    parsed = json.loads(msg)
                    if parsed.get("type") in ("pipeline_complete", "run_finished"):
                        break
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            bus.unsubscribe_run(run_id, queue)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/campaigns/{campaign_id}/stream")
async def stream_campaign_events(campaign_id: int):
    """Server-Sent Events stream for live Clay-style Lead Workspace updates."""
    bus = get_event_bus()
    queue = bus.subscribe_campaign(campaign_id)

    async def _gen():
        try:
            yield f"data: {json.dumps({'type': 'connected', 'campaign_id': campaign_id})}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            bus.unsubscribe_campaign(campaign_id, queue)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- companies, facts, drafts, caller cockpit ------------------------------


@app.get("/api/companies", response_model=list[schemas.CompanyListItem])
def list_companies(
    campaign_id: int | None = None,
    record_kind: str | None = None,
    qualification_status: str | None = None,
    workflow_status: str | None = None,
    search: str | None = None,
    db: Session = Depends(get_db),
) -> list[schemas.CompanyListItem]:
    stmt = select(Company).order_by(Company.lead_fit_score.desc().nullslast(), Company.id.desc())
    if campaign_id is not None:
        stmt = stmt.where(Company.campaign_id == campaign_id)
    if record_kind:
        stmt = stmt.where(Company.record_kind == record_kind)
    if qualification_status:
        stmt = stmt.where(Company.qualification_status == qualification_status)
    if workflow_status:
        stmt = stmt.where(Company.workflow_status == workflow_status)
    rows = list(db.scalars(stmt).all())
    if search:
        q = search.strip().lower()
        rows = [
            c for c in rows
            if q in (c.canonical_name or "").lower()
            or q in (c.website_domain or "").lower()
            or q in (c.sector or "").lower()
            or q in (c.hq_city or "").lower()
        ]
    return [_company_list_item(db, c) for c in rows]


@app.get("/api/campaigns/{campaign_id}/companies", response_model=list[schemas.CompanyListItem])
def list_campaign_companies(campaign_id: int, db: Session = Depends(get_db)) -> list[schemas.CompanyListItem]:
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    companies = db.scalars(
        select(Company)
        .where(Company.campaign_id == campaign_id)
        .order_by(Company.lead_fit_score.desc().nullslast(), Company.id.desc())
    ).all()
    return [_company_list_item(db, c) for c in companies]


@app.get("/api/campaigns/{campaign_id}/export-csv")
def export_campaign_csv(campaign_id: int, db: Session = Depends(get_db)):
    """Evidence-preserving CSV export (never exposes unverified private personal data)."""
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")

    companies = db.scalars(
        select(Company).where(Company.campaign_id == campaign_id).order_by(Company.lead_fit_score.desc().nullslast())
    ).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Company", "Domain", "Country", "HQ City", "Sector", "Employees",
        "Fit Score", "Evidence Confidence", "Qualification", "Safety Status",
        "Approval", "Email Suite", "ATS / Open Roles", "Tech Stack", "Source Proof URLs",
    ])
    for c in companies:
        urls = [
            s.source_url for s in db.scalars(
                select(SourceRecord).where(SourceRecord.company_id == c.id, SourceRecord.source_url.is_not(None))
            ).all()[:4]
            if s.source_url
        ]
        emp = f"{c.employee_min}-{c.employee_max}" if c.employee_min else "Unknown"
        writer.writerow([
            c.canonical_name, c.website_domain or "", c.country or "Unknown", c.hq_city or "",
            c.sector or "", emp, c.lead_fit_score if c.lead_fit_score is not None else "",
            c.evidence_confidence if c.evidence_confidence is not None else "",
            c.qualification_status or "pending", c.safety_status, c.approval_status or "pending",
            c.email_provider or "", f"{c.ats_platform or ''} ({c.open_roles_count})",
            ", ".join(c.tech_stack[:8]), " | ".join(urls),
        ])

    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="campaign_{campaign_id}_leads.csv"'},
    )


@app.get("/api/companies/needing-review", response_model=list[schemas.CompanyListItem])
def list_companies_needing_review(db: Session = Depends(get_db)) -> list[schemas.CompanyListItem]:
    companies = db.scalars(
        select(Company)
        .where(
            (Company.qualification_status == "needs_review")
            | ((Company.qualification_status == "qualified") & (Company.approval_status.is_(None)))
        )
        .order_by(Company.lead_fit_score.desc().nullslast(), Company.id.desc())
    ).all()
    return [_company_list_item(db, c) for c in companies]


@app.get("/api/companies/{company_id}/sources", response_model=list[schemas.SourceRecordOut])
def list_company_sources(company_id: int, db: Session = Depends(get_db)) -> list[schemas.SourceRecordOut]:
    if db.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail="Company not found")
    records = db.scalars(
        select(SourceRecord).where(SourceRecord.company_id == company_id).order_by(SourceRecord.retrieved_at.desc())
    ).all()
    return [
        schemas.SourceRecordOut(
            id=r.id,
            company_id=r.company_id,
            source_type=r.source_type,
            provider=r.provider,
            source_url=r.source_url,
            retrieved_at=r.retrieved_at,
            published_at=r.published_at,
            status=r.status,
            error_message=r.error_message,
            raw_payload=json.loads(r.raw_payload_json or "{}") if r.raw_payload_json else {},
        )
        for r in records
    ]


@app.get("/api/companies/{company_id}", response_model=schemas.CompanyDetail)
def get_company(company_id: int, db: Session = Depends(get_db)) -> schemas.CompanyDetail:
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")

    sources = db.scalars(
        select(SourceRecord).where(SourceRecord.company_id == company_id).order_by(SourceRecord.retrieved_at.desc())
    ).all()
    facts = db.scalars(select(Fact).where(Fact.company_id == company_id).order_by(Fact.id.asc())).all()
    people = db.scalars(select(Person).where(Person.company_id == company_id).order_by(Person.id.asc())).all()
    drafts = db.scalars(select(OutreachDraft).where(OutreachDraft.company_id == company_id).order_by(OutreachDraft.id.asc())).all()
    events = db.scalars(select(OutreachEvent).where(OutreachEvent.company_id == company_id).order_by(OutreachEvent.occurred_at.desc())).all()
    notes = db.scalars(select(CallNote).where(CallNote.company_id == company_id).order_by(CallNote.created_at.desc())).all()

    base = schemas.CompanyOut.model_validate(company)
    return schemas.CompanyDetail(
        **base.model_dump(),
        sources=[
            schemas.SourceRecordOut(
                id=r.id,
                company_id=r.company_id,
                source_type=r.source_type,
                provider=r.provider,
                source_url=r.source_url,
                retrieved_at=r.retrieved_at,
                published_at=r.published_at,
                status=r.status,
                error_message=r.error_message,
                raw_payload=json.loads(r.raw_payload_json or "{}") if r.raw_payload_json else {},
            )
            for r in sources
        ],
        facts=[
            schemas.FactOut(
                id=f.id,
                company_id=f.company_id,
                field_name=f.field_name,
                field_value=f.field_value,
                status=f.status,
                confidence=f.confidence,
                independent_source_count=f.independent_source_count,
                conflicting_values=f.conflicting_values,
                verified_at=f.verified_at,
                reviewer_note=f.reviewer_note,
                evidence=[schemas.FactEvidenceOut.model_validate(ev) for ev in f.evidence],
            )
            for f in facts
        ],
        people=[schemas.PersonOut.model_validate(p) for p in people],
        drafts=[
            schemas.OutreachDraftOut(
                id=d.id,
                company_id=d.company_id,
                person_id=d.person_id,
                channel=d.channel,
                subject=d.subject,
                body=d.body,
                suggested_questions=d.suggested_questions,
                evidence_ids=d.evidence_ids,
                personalization_type=d.personalization_type,
                fallback_used=d.fallback_used,
                version=d.version,
                status=d.status,
                approved_by=d.approved_by,
                approved_at=d.approved_at,
                model_name=d.model_name,
                updated_at=d.updated_at,
            )
            for d in drafts
        ],
        outreach_events=[
            schemas.OutreachEventOut(
                id=e.id,
                company_id=e.company_id,
                channel=e.channel,
                event_type=e.event_type,
                is_manual=e.is_manual,
                is_dry_run=e.is_dry_run,
                meta=e.meta,
                occurred_at=e.occurred_at,
            )
            for e in events
        ],
        call_notes=[schemas.CallNoteOut.model_validate(n) for n in notes],
        dry_run_report=_build_dry_run_report(company),
    )


@app.post("/api/companies/{company_id}/approve", response_model=schemas.CompanyDetail)
def approve_company(company_id: int, db: Session = Depends(get_db)) -> schemas.CompanyDetail:
    """Approve lead & drafts, run dry-run safety evaluation, promote to call_ready."""
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    if company.is_excluded:
        raise HTTPException(status_code=409, detail=f"Cannot approve suppressed/excluded lead: {company.exclusion_reason}")

    now = utcnow()
    company.approval_status = "approved"
    company.approved_at = now
    company.approved_by = "Sales Reviewer"
    company.workflow_status = "call_ready"
    company.safety_status = "dry_run_ready"

    for draft in db.scalars(select(OutreachDraft).where(OutreachDraft.company_id == company_id)).all():
        if draft.status != "rejected":
            draft.status = "approved"
            draft.approved_by = "Sales Reviewer"
            draft.approved_at = now

    db.add(
        OutreachEvent(
            company_id=company_id,
            channel="all",
            event_type="approved",
            is_manual=True,
            is_dry_run=True,
            metadata_json=json.dumps({"approved_by": "Sales Reviewer", "messages_sent": 0}),
        )
    )
    _queue_crm_outbox(db, company, "lead_approved_call_ready")
    db.commit()
    return get_company(company_id=company_id, db=db)


@app.post("/api/companies/{company_id}/reject", response_model=schemas.CompanyDetail)
def reject_company(company_id: int, db: Session = Depends(get_db)) -> schemas.CompanyDetail:
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")

    now = utcnow()
    company.approval_status = "rejected"
    company.approved_at = now
    company.approved_by = "Sales Reviewer"
    company.workflow_status = "rejected"
    db.add(
        OutreachEvent(
            company_id=company_id,
            channel="all",
            event_type="rejected",
            is_manual=True,
            is_dry_run=True,
            metadata_json=json.dumps({"rejected_by": "Sales Reviewer"}),
        )
    )
    db.commit()
    return get_company(company_id=company_id, db=db)


@app.post("/api/companies/{company_id}/regenerate-research", response_model=schemas.CompanyDetail)
def regenerate_research(company_id: int, db: Session = Depends(get_db)) -> schemas.CompanyDetail:
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    generate_and_persist_research_and_drafts(company_id, company.campaign_id)
    return get_company(company_id=company_id, db=db)


@app.put("/api/drafts/{draft_id}", response_model=schemas.OutreachDraftOut)
def update_draft(draft_id: int, payload: schemas.DraftUpdateRequest, db: Session = Depends(get_db)) -> schemas.OutreachDraftOut:
    draft = db.get(OutreachDraft, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    if payload.subject is not None:
        draft.subject = payload.subject
    draft.body = payload.body
    if payload.suggested_questions is not None:
        draft.suggested_questions_json = json.dumps(payload.suggested_questions, ensure_ascii=False)
    draft.version += 1
    # Editing invalidates stale approval until re-approved
    draft.status = "draft"
    draft.approved_at = None
    db.add(
        OutreachEvent(
            company_id=draft.company_id,
            channel=draft.channel,
            event_type="draft_edited",
            is_manual=True,
            is_dry_run=True,
            metadata_json=json.dumps({"draft_id": draft.id, "version": draft.version}),
        )
    )
    db.commit()
    db.refresh(draft)
    return schemas.OutreachDraftOut(
        id=draft.id,
        company_id=draft.company_id,
        person_id=draft.person_id,
        channel=draft.channel,
        subject=draft.subject,
        body=draft.body,
        suggested_questions=draft.suggested_questions,
        evidence_ids=draft.evidence_ids,
        personalization_type=draft.personalization_type,
        fallback_used=draft.fallback_used,
        version=draft.version,
        status=draft.status,
        approved_by=draft.approved_by,
        approved_at=draft.approved_at,
        model_name=draft.model_name,
        updated_at=draft.updated_at,
    )


@app.post("/api/drafts/{draft_id}/approve", response_model=schemas.OutreachDraftOut)
def approve_draft(draft_id: int, db: Session = Depends(get_db)) -> schemas.OutreachDraftOut:
    draft = db.get(OutreachDraft, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    draft.status = "approved"
    draft.approved_by = "Sales Reviewer"
    draft.approved_at = utcnow()
    db.add(
        OutreachEvent(
            company_id=draft.company_id,
            channel=draft.channel,
            event_type="draft_approved",
            is_manual=True,
            is_dry_run=True,
            metadata_json=json.dumps({"draft_id": draft.id, "version": draft.version}),
        )
    )
    db.commit()
    db.refresh(draft)
    return schemas.OutreachDraftOut(
        id=draft.id,
        company_id=draft.company_id,
        person_id=draft.person_id,
        channel=draft.channel,
        subject=draft.subject,
        body=draft.body,
        suggested_questions=draft.suggested_questions,
        evidence_ids=draft.evidence_ids,
        personalization_type=draft.personalization_type,
        fallback_used=draft.fallback_used,
        version=draft.version,
        status=draft.status,
        approved_by=draft.approved_by,
        approved_at=draft.approved_at,
        model_name=draft.model_name,
        updated_at=draft.updated_at,
    )


@app.post("/api/companies/{company_id}/call-notes", response_model=schemas.CallNoteOut, status_code=201)
def create_call_note(
    company_id: int, payload: schemas.CallNoteCreate, db: Session = Depends(get_db)
) -> schemas.CallNoteOut:
    """Save Caller Cockpit outcome & notes. If outcome is do_not_contact, suppresses globally."""
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")

    note = CallNote(
        company_id=company_id,
        person_id=payload.person_id,
        outcome=payload.outcome,
        notes=payload.notes.strip(),
        created_by=payload.created_by,
    )
    db.add(note)
    db.add(
        OutreachEvent(
            company_id=company_id,
            person_id=payload.person_id,
            channel="phone",
            event_type="call_outcome_logged",
            is_manual=True,
            is_dry_run=True,
            metadata_json=json.dumps({"outcome": payload.outcome, "notes": payload.notes[:200]}),
        )
    )

    if payload.outcome == "do_not_contact":
        company.is_excluded = True
        company.exclusion_reason = "Caller logged Do-Not-Contact request"
        company.safety_status = "blocked_dnc"
        company.workflow_status = "blocked"
        target_val = normalize_suppression_value(
            "domain" if company.website_domain else "company",
            company.website_domain or company.canonical_name,
        )
        exists = db.scalar(select(SuppressionEntry).where(SuppressionEntry.normalized_value == target_val))
        if exists is None:
            db.add(
                SuppressionEntry(
                    entity_type="domain" if company.website_domain else "company",
                    normalized_value=target_val,
                    reason="Caller logged opt-out / Do Not Contact",
                    source="caller_cockpit",
                )
            )
    elif payload.outcome == "connected_interested":
        company.workflow_status = "closed"

    _queue_crm_outbox(db, company, f"call_outcome:{payload.outcome}", {"notes": payload.notes})
    db.commit()
    db.refresh(note)
    return schemas.CallNoteOut.model_validate(note)


@app.post("/api/companies/{company_id}/manual-event", response_model=schemas.OutreachEventOut, status_code=201)
def log_manual_outreach_event(
    company_id: int, payload: schemas.ManualOutreachLogRequest, db: Session = Depends(get_db)
) -> schemas.OutreachEventOut:
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    ev = OutreachEvent(
        company_id=company_id,
        channel=payload.channel,
        event_type=payload.event_type,
        is_manual=True,
        is_dry_run=True,
        metadata_json=json.dumps({"note": payload.note}),
    )
    db.add(ev)
    if payload.event_type == "opt_out":
        company.is_excluded = True
        company.safety_status = "blocked_dnc"
        company.workflow_status = "blocked"
        val = normalize_suppression_value("domain" if company.website_domain else "company", company.website_domain or company.canonical_name)
        if db.scalar(select(SuppressionEntry).where(SuppressionEntry.normalized_value == val)) is None:
            db.add(SuppressionEntry(entity_type="domain" if company.website_domain else "company", normalized_value=val, reason="Manual opt-out logged", source="manual_opt_out"))
    db.commit()
    db.refresh(ev)
    return schemas.OutreachEventOut(
        id=ev.id,
        company_id=ev.company_id,
        channel=ev.channel,
        event_type=ev.event_type,
        is_manual=ev.is_manual,
        is_dry_run=ev.is_dry_run,
        meta=ev.meta,
        occurred_at=ev.occurred_at,
    )


# --- conflict resolution, suppression, accuracy audit & crm outbox ---------


@app.get("/api/review/conflicts", response_model=list[schemas.FactOut])
def list_fact_conflicts(db: Session = Depends(get_db)) -> list[schemas.FactOut]:
    facts = db.scalars(select(Fact).where(Fact.status == "conflicting").order_by(Fact.id.desc())).all()
    return [
        schemas.FactOut(
            id=f.id,
            company_id=f.company_id,
            field_name=f.field_name,
            field_value=f.field_value,
            status=f.status,
            confidence=f.confidence,
            independent_source_count=f.independent_source_count,
            conflicting_values=f.conflicting_values,
            verified_at=f.verified_at,
            reviewer_note=f.reviewer_note,
            evidence=[schemas.FactEvidenceOut.model_validate(ev) for ev in f.evidence],
        )
        for f in facts
    ]


@app.post("/api/facts/{fact_id}/resolve", response_model=schemas.FactOut)
def resolve_fact_conflict(
    fact_id: int, payload: schemas.FactResolveRequest, db: Session = Depends(get_db)
) -> schemas.FactOut:
    fact = db.get(Fact, fact_id)
    if fact is None:
        raise HTTPException(status_code=404, detail="Fact not found")

    company = db.get(Company, fact.company_id)
    if payload.keep_unknown:
        fact.status = "unverified"
        fact.reviewer_note = payload.reviewer_note or "Kept unknown by reviewer"
    elif payload.chosen_value:
        fact.field_value = payload.chosen_value.strip()
        fact.status = "verified"
        fact.confidence = 95
        fact.verified_at = utcnow()
        fact.reviewer_note = payload.reviewer_note or "Resolved by human reviewer"
        if company:
            if fact.field_name == "country":
                company.country = fact.field_value
            elif fact.field_name == "sector":
                company.sector = fact.field_value
            elif fact.field_name == "hq_city":
                company.hq_city = fact.field_value
    db.commit()

    # Re-score company cleanly after resolution
    if company:
        campaign = db.get(Campaign, company.campaign_id)
        score = score_company(company, campaign)
        company.lead_fit_score = score.total_score
        company.evidence_confidence = score.confidence
        company.qualification_status = score.qualification_status
        company.qualification_reason = score.qualification_reason
        company.safety_status = score.safety_status
        db.commit()

    db.refresh(fact)
    return schemas.FactOut(
        id=fact.id,
        company_id=fact.company_id,
        field_name=fact.field_name,
        field_value=fact.field_value,
        status=fact.status,
        confidence=fact.confidence,
        independent_source_count=fact.independent_source_count,
        conflicting_values=fact.conflicting_values,
        verified_at=fact.verified_at,
        reviewer_note=fact.reviewer_note,
        evidence=[schemas.FactEvidenceOut.model_validate(ev) for ev in fact.evidence],
    )


@app.get("/api/suppression", response_model=list[schemas.SuppressionOut])
def list_suppression(db: Session = Depends(get_db)) -> list[schemas.SuppressionOut]:
    rows = db.scalars(select(SuppressionEntry).order_by(SuppressionEntry.id.desc())).all()
    return [schemas.SuppressionOut.model_validate(r) for r in rows]


@app.post("/api/suppression", response_model=schemas.SuppressionOut, status_code=201)
def add_suppression(payload: schemas.SuppressionCreate, db: Session = Depends(get_db)) -> schemas.SuppressionOut:
    norm = normalize_suppression_value(payload.entity_type, payload.value)
    if not norm:
        raise HTTPException(status_code=422, detail="Suppression value cannot be empty")
    existing = db.scalar(select(SuppressionEntry).where(SuppressionEntry.normalized_value == norm))
    if existing:
        return schemas.SuppressionOut.model_validate(existing)

    entry = SuppressionEntry(
        entity_type=payload.entity_type,
        normalized_value=norm,
        reason=payload.reason.strip() or "Manual Do-Not-Contact suppression",
        source="user_dnc",
    )
    db.add(entry)
    # Retroactively flag matching companies in the workspace
    for c in db.scalars(select(Company)).all():
        match = (
            (payload.entity_type == "domain" and c.website_domain == norm)
            or (payload.entity_type == "company" and c.normalized_name == norm)
        )
        if match:
            c.is_excluded = True
            c.exclusion_reason = f"Global DNC ({payload.entity_type}: {norm}) — {entry.reason}"
            c.safety_status = "blocked_dnc"
            c.workflow_status = "blocked"
    db.commit()
    db.refresh(entry)
    return schemas.SuppressionOut.model_validate(entry)


@app.delete("/api/suppression/{entry_id}", status_code=204)
def remove_suppression(entry_id: int, db: Session = Depends(get_db)) -> None:
    entry = db.get(SuppressionEntry, entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Suppression entry not found")
    db.delete(entry)
    db.commit()


@app.get("/api/audit/facts")
def get_accuracy_audit(limit: int = 100, db: Session = Depends(get_db)) -> dict[str, Any]:
    """90% verified-fact manual accuracy audit workbench."""
    facts = db.scalars(
        select(Fact)
        .where(Fact.status.in_(["verified", "supported"]))
        .order_by(Fact.status.desc(), Fact.id.desc())
        .limit(min(limit, 200))
    ).all()
    samples = {s.fact_id: s for s in db.scalars(select(AuditSample)).all()}

    items = []
    for f in facts:
        comp = db.get(Company, f.company_id)
        s = samples.get(f.id)
        items.append({
            "fact_id": f.id,
            "company_id": f.company_id,
            "company_name": comp.canonical_name if comp else f"Company #{f.company_id}",
            "field_name": f.field_name,
            "field_value": f.field_value,
            "status": f.status,
            "independent_source_count": f.independent_source_count,
            "sources": [
                {"provider": ev.provider, "source_url": ev.source_url, "excerpt": ev.excerpt}
                for ev in f.evidence[:3]
            ],
            "verdict": s.verdict if s else None,
            "reviewer_note": s.reviewer_note if s else None,
            "reviewed_at": s.reviewed_at.isoformat() if s and s.reviewed_at else None,
        })

    reviewed = [s for s in samples.values()]
    correct = sum(1 for s in reviewed if s.verdict == "correct")
    incorrect = sum(1 for s in reviewed if s.verdict == "incorrect")
    uncertain = sum(1 for s in reviewed if s.verdict == "uncertain")
    accuracy_pct = round((correct / len(reviewed)) * 100, 1) if reviewed else None

    return {
        "target_accuracy_pct": 90.0,
        "reviewed_count": len(reviewed),
        "correct_count": correct,
        "incorrect_count": incorrect,
        "uncertain_count": uncertain,
        "measured_accuracy_pct": accuracy_pct,
        "items": items,
    }


@app.post("/api/audit/facts/{fact_id}")
def record_audit_verdict(
    fact_id: int, payload: schemas.AuditVerdictRequest, db: Session = Depends(get_db)
) -> dict[str, Any]:
    fact = db.get(Fact, fact_id)
    if fact is None:
        raise HTTPException(status_code=404, detail="Fact not found")
    existing = db.scalar(select(AuditSample).where(AuditSample.fact_id == fact_id))
    if existing:
        existing.verdict = payload.verdict
        existing.reviewer_note = payload.reviewer_note
        existing.reviewed_by = payload.reviewed_by
        existing.reviewed_at = utcnow()
    else:
        db.add(
            AuditSample(
                fact_id=fact_id,
                company_id=fact.company_id,
                verdict=payload.verdict,
                reviewer_note=payload.reviewer_note,
                reviewed_by=payload.reviewed_by,
            )
        )
    db.commit()
    return {"status": "saved", "fact_id": fact_id, "verdict": payload.verdict}


@app.get("/api/crm/outbox", response_model=list[schemas.CrmOutboxOut])
def list_crm_outbox(db: Session = Depends(get_db)) -> list[schemas.CrmOutboxOut]:
    rows = db.scalars(select(CrmOutboxItem).order_by(CrmOutboxItem.id.desc()).limit(100)).all()
    return [
        schemas.CrmOutboxOut(
            id=r.id,
            company_id=r.company_id,
            crm_target=r.crm_target,
            event_type=r.event_type,
            payload=json.loads(r.payload_json or "{}"),
            status=r.status,
            attempts=r.attempts,
            last_error=r.last_error,
            created_at=r.created_at,
        )
        for r in rows
    ]


# --- workflow runs ---------------------------------------------------------


@app.post("/api/runs", response_model=schemas.RunOut, status_code=201)
def create_run(payload: schemas.RunCreate, db: Session = Depends(get_db)) -> schemas.RunOut:
    campaign = db.get(Campaign, payload.campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")

    company: Company | None
    if payload.company_id is not None:
        company = db.get(Company, payload.company_id)
        if company is None:
            raise HTTPException(status_code=404, detail="Company not found")
        if company.campaign_id != campaign.id:
            raise HTTPException(status_code=422, detail="Company does not belong to this campaign")
        is_test = company.record_kind == "test_seed"
    else:
        assert payload.company is not None
        normalized = payload.company.canonical_name.strip().lower()
        company = Company(
            campaign_id=campaign.id,
            canonical_name=payload.company.canonical_name,
            normalized_name=normalized,
            website_domain=payload.company.website_domain,
            country=payload.company.country,
            sector=payload.company.sector,
            employee_min=payload.company.employee_min,
            employee_max=payload.company.employee_max,
            record_kind="test_seed",
            workflow_status="discovered",
        )
        db.add(company)
        db.flush()
        db.add(
            SourceRecord(
                company_id=company.id,
                source_type="manual_test_seed",
                provider="user_input",
                status="success_with_results",
                source_url=None,
                raw_payload_json=None,
            )
        )
        db.commit()
        db.refresh(company)
        is_test = True

    run = WorkflowRun(
        campaign_id=campaign.id,
        company_id=company.id,
        run_type="qualification",
        status="running",
        is_test_run=is_test,
        started_at=utcnow(),
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    try:
        run_workflow(run.id, fail_at=payload.fail_at)
    except Exception as exc:  # pragma: no cover
        run.status = "failed"
        run.outcome = "stopped_after_error"
        run.error_code = "graph_failure"
        run.error_message = f"{type(exc).__name__}: {exc}"
        run.finished_at = utcnow()
        db.commit()

    db.refresh(run)
    return _run_to_out(run)


@app.get("/api/runs", response_model=list[schemas.RunOut])
def list_runs(
    campaign_id: int | None = None,
    limit: int = 50,
    db: Session = Depends(get_db),
) -> list[schemas.RunOut]:
    stmt = select(WorkflowRun).order_by(WorkflowRun.id.desc()).limit(min(limit, 200))
    if campaign_id is not None:
        stmt = stmt.where(WorkflowRun.campaign_id == campaign_id)
    return [_run_to_out(r) for r in db.scalars(stmt).all()]


@app.get("/api/runs/{run_id}", response_model=schemas.RunOut)
def get_run(run_id: int, db: Session = Depends(get_db)) -> schemas.RunOut:
    run = db.get(WorkflowRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    return _run_to_out(run)


@app.post("/api/runs/{run_id}/pause", response_model=schemas.RunOut)
def pause_run(run_id: int, db: Session = Depends(get_db)) -> schemas.RunOut:
    run = db.get(WorkflowRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    run.paused = True
    db.commit()
    db.refresh(run)
    return _run_to_out(run)


@app.post("/api/runs/{run_id}/resume", response_model=schemas.RunOut)
def resume_run(run_id: int, db: Session = Depends(get_db)) -> schemas.RunOut:
    run = db.get(WorkflowRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    run.paused = False
    db.commit()
    db.refresh(run)
    return _run_to_out(run)


@app.post("/api/runs/{run_id}/retry", response_model=schemas.RunOut, status_code=201)
def retry_run(run_id: int, db: Session = Depends(get_db)) -> schemas.RunOut:
    original = db.get(WorkflowRun, run_id)
    if original is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")

    run = WorkflowRun(
        campaign_id=original.campaign_id,
        company_id=original.company_id,
        run_type=original.run_type,
        status="running",
        is_test_run=original.is_test_run,
        started_at=utcnow(),
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    run_workflow(run.id, fail_at=None)
    db.refresh(run)
    return _run_to_out(run)


@app.post("/api/runs/{run_id}/events", response_model=schemas.StageEventOut, status_code=201)
def log_manual_event(
    run_id: int,
    payload: dict[str, Any],
    db: Session = Depends(get_db),
) -> schemas.StageEventOut:
    run = db.get(WorkflowRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")

    event = StageEvent(
        run_id=run.id,
        stage=str(payload.get("stage", "manual_note")),
        status=str(payload.get("status", "ok")),
        started_at=utcnow(),
        finished_at=utcnow(),
        error_message=payload.get("message"),
        details_json=json.dumps(
            {"manual": True, **(payload.get("details") or {})}, ensure_ascii=False, default=str
        ),
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return schemas.StageEventOut(
        id=event.id,
        stage=event.stage,
        status=event.status,
        attempt=event.attempt,
        started_at=event.started_at,
        finished_at=event.finished_at,
        error_code=event.error_code,
        error_message=event.error_message,
        details=event.details,
    )


# --- discovery runs --------------------------------------------------------


def _discovery_run_to_out(run: WorkflowRun) -> schemas.DiscoveryRunOut:
    event_list = list(run.events)
    companies_discovered = sum(
        1
        for e in event_list
        if e.stage == "find"
        for detail in [e.details]
        if detail.get("created_companies")
        for _ in detail.get("created_companies", [])
    )
    duplicates_found = sum(
        1
        for e in event_list
        if e.stage == "find"
        for detail in [e.details]
        if detail.get("duplicates")
        for _ in detail.get("duplicates", [])
    )

    return schemas.DiscoveryRunOut(
        id=run.id,
        campaign_id=run.campaign_id,
        campaign_name=run.campaign.name if run.campaign else None,
        run_type=run.run_type,
        status=run.status,
        outcome=run.outcome,
        review_reason=run.review_reason,
        error_code=run.error_code,
        error_message=run.error_message,
        is_test_run=run.is_test_run,
        started_at=run.started_at,
        finished_at=run.finished_at,
        events=[
            schemas.StageEventOut(
                id=e.id,
                stage=e.stage,
                status=e.status,
                attempt=e.attempt,
                started_at=e.started_at,
                finished_at=e.finished_at,
                error_code=e.error_code,
                error_message=e.error_message,
                details=e.details,
            )
            for e in event_list
        ],
        companies_discovered=companies_discovered,
        companies_created=companies_discovered,
        duplicates_found=duplicates_found,
    )


@app.post("/api/discovery", response_model=schemas.DiscoveryRunOut, status_code=201)
def create_discovery_run(
    payload: schemas.DiscoveryRunCreate, db: Session = Depends(get_db)
) -> schemas.DiscoveryRunOut:
    campaign = db.get(Campaign, payload.campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")

    settings_copy = campaign.settings.copy()
    if payload.max_results is not None:
        settings_copy["max_discovery_results"] = payload.max_results

    run = WorkflowRun(
        campaign_id=campaign.id,
        company_id=None,
        run_type="discovery",
        status="running",
        is_test_run=bool(os.getenv("PYTEST_CURRENT_TEST")),
        started_at=utcnow(),
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    try:
        original_settings_json = campaign.settings_json
        campaign.settings_json = json.dumps(settings_copy, ensure_ascii=False)
        db.add(campaign)
        db.commit()

        run_workflow(run.id, fail_at=payload.fail_at)

        campaign.settings_json = original_settings_json
        db.add(campaign)
        db.commit()
    except Exception as exc:
        run.status = "failed"
        run.outcome = "stopped_after_error"
        run.error_code = "graph_failure"
        run.error_message = f"{type(exc).__name__}: {exc}"
        run.finished_at = utcnow()
        db.commit()

    db.refresh(run)
    return _discovery_run_to_out(run)


@app.get("/api/discovery", response_model=list[schemas.DiscoveryRunOut])
def list_discovery_runs(
    campaign_id: int | None = None,
    limit: int = 50,
    db: Session = Depends(get_db),
) -> list[schemas.DiscoveryRunOut]:
    stmt = (
        select(WorkflowRun)
        .where(WorkflowRun.run_type == "discovery")
        .order_by(WorkflowRun.id.desc())
        .limit(min(limit, 200))
    )
    if campaign_id is not None:
        stmt = stmt.where(WorkflowRun.campaign_id == campaign_id)
    return [_discovery_run_to_out(r) for r in db.scalars(stmt).all()]


@app.get("/api/discovery/{run_id}", response_model=schemas.DiscoveryRunOut)
def get_discovery_run(run_id: int, db: Session = Depends(get_db)) -> schemas.DiscoveryRunOut:
    run = db.get(WorkflowRun, run_id)
    if run is None or run.run_type != "discovery":
        raise HTTPException(status_code=404, detail="Discovery run not found")
    return _discovery_run_to_out(run)


# --- overview --------------------------------------------------------------


@app.get("/api/overview", response_model=schemas.OverviewOut)
def overview(db: Session = Depends(get_db)) -> schemas.OverviewOut:
    campaign_count = db.scalar(select(func.count()).select_from(Campaign)) or 0
    company_total = db.scalar(select(func.count()).select_from(Company)) or 0
    test_count = db.scalar(select(func.count()).select_from(Company).where(Company.record_kind == "test_seed")) or 0
    qualified_count = db.scalar(select(func.count()).select_from(Company).where(Company.qualification_status == "qualified")) or 0
    review_companies = db.scalar(select(func.count()).select_from(Company).where(Company.qualification_status == "needs_review")) or 0
    approved_count = db.scalar(select(func.count()).select_from(Company).where(Company.approval_status == "approved")) or 0
    call_ready_count = db.scalar(select(func.count()).select_from(Company).where(Company.workflow_status == "call_ready")) or 0
    blocked_count = db.scalar(select(func.count()).select_from(Company).where(Company.is_excluded.is_(True))) or 0
    run_total = db.scalar(select(func.count()).select_from(WorkflowRun)) or 0

    status_rows = db.execute(select(WorkflowRun.status, func.count()).group_by(WorkflowRun.status)).all()
    runs_by_status = {str(status): int(count) for status, count in status_rows}
    recent_runs = db.scalars(select(WorkflowRun).order_by(WorkflowRun.id.desc()).limit(6)).all()

    next_actions: list[str] = []
    if campaign_count == 0:
        next_actions.append("Pick a 1-click industry preset on Campaigns to launch a live B2B pipeline.")
    elif company_total == 0:
        next_actions.append("Click 'Launch Full Pipeline' on a campaign to discover, enrich, score, and draft leads automatically.")
    if review_companies > 0:
        next_actions.append(f"{review_companies} account(s) need human review or conflict resolution in the Review Queue.")
    if call_ready_count > 0:
        next_actions.append(f"{call_ready_count} approved account(s) are ready in the Caller Cockpit.")
    if runs_by_status.get("failed", 0) > 0:
        next_actions.append(f"{runs_by_status['failed']} workflow run(s) stopped after an error — inspect Workflow runs.")
    if not next_actions:
        next_actions.append("All active accounts processed. Review qualified leads or start a new campaign.")

    return schemas.OverviewOut(
        generated_at=utcnow(),
        counts=schemas.OverviewCounts(
            campaigns=campaign_count,
            companies=company_total,
            test_companies=test_count,
            retrieved_companies=max(company_total - test_count, 0),
            qualified_companies=qualified_count,
            needs_review_companies=review_companies,
            approved_companies=approved_count,
            call_ready_companies=call_ready_count,
            blocked_companies=blocked_count,
            runs=run_total,
            runs_by_status=runs_by_status,
        ),
        safety=schemas.SafetyOut(**describe_safety()),
        sources=get_sources_health(),
        recent_runs=[_run_to_out(r) for r in recent_runs],
        next_actions=next_actions,
        usage=_usage_summary(db),
    )

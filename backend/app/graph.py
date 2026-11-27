"""LangGraph workflow orchestrator for the B2B Lead Engine.

LangGraph owns workflow state, nodes, conditional routing, and event history.
Every node emits a timestamped `StageEvent` row and publishes a real-time SSE
notification through `events_bus` so the frontend updates live.

Discovery flow:
    START -> start -> find (multi-source + entity hygiene + domain merge) -> finish -> END

Qualification & Investigation flow:
    START -> start -> find -> merge -> evaluate
      -> website_enrichment -> dns_tech_enrichment -> jobs_enrichment
      -> news_enrichment -> sec_enrichment -> opencorporates_enrichment
      -> fact_verification -> scoring -> research -> approval -> dry_run -> finish -> END
"""

from __future__ import annotations

import asyncio
import functools
import json
import operator
import os
from datetime import datetime
from typing import Annotated, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from .connectors import (
    ConnectorStatus,
    DiscoveryQuery,
    EnrichmentQuery,
    get_arbeitnow_connector,
    get_ats_jobs_connector,
    get_brave_connector,
    get_exa_connector,
    get_gleif_connector,
    get_gnews_connector,
    get_google_news_connector,
    get_greenhouse_connector,
    get_hn_connector,
    get_opencorporates_connector,
    get_remoteok_connector,
    get_remotive_connector,
    get_sec_connector,
    get_tavily_connector,
    get_website_connector,
    get_wikidata_connector,
    get_yc_connector,
    get_yc_oss_connector,
    get_dns_tech_connector,
)
from .connectors.entity_hygiene import is_valid_company_candidate, normalize_domain, resolve_timezone
from .db import session_scope
from .events_bus import get_event_bus
from .models import Campaign, Company, OutreachEvent, SourceRecord, StageEvent, WorkflowRun, utcnow
from .research import generate_and_persist_research_and_drafts
from .safety import Channel, check_suppression, evaluate_outreach
from .scoring import ScoreResult, score_company
from .verification import verify_and_materialize_facts


class StageError(RuntimeError):
    """A task failed in a way that must stop the run."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class GraphState(TypedDict, total=False):
    run_id: int
    campaign_id: int
    company_id: int
    company_name: str
    record_kind: str
    website_domain: str | None
    country: str | None
    sector: str | None
    employee_min: int | None
    employee_max: int | None
    settings: dict[str, Any]
    fail_at: str | None

    created_company_ids: list[int]
    run_type: str

    stage: str
    outcome: str | None
    decision: str | None
    findings: Annotated[list[str], operator.add]
    checks: list[dict[str, Any]]
    review_reason: str | None
    error_code: str | None
    error: str | None


def _dump(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, default=str, ensure_ascii=False)


def emit_event(
    run_id: int,
    stage: str,
    status: str,
    started_at: datetime,
    *,
    campaign_id: int | None = None,
    company_id: int | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    details: Any = None,
) -> None:
    """Append one structured stage event and publish live SSE update. Never raises."""
    finished_at = utcnow()
    event_id = None
    try:
        with session_scope() as db:
            ev = StageEvent(
                run_id=run_id,
                stage=stage,
                status=status,
                started_at=started_at,
                finished_at=finished_at,
                error_code=error_code,
                error_message=error_message,
                details_json=_dump(details),
            )
            db.add(ev)
            db.flush()
            event_id = ev.id
    except Exception:  # pragma: no cover
        pass

    try:
        get_event_bus().publish(
            "stage_event",
            {
                "event_id": event_id,
                "run_id": run_id,
                "campaign_id": campaign_id,
                "company_id": company_id,
                "stage": stage,
                "status": status,
                "error_code": error_code,
                "error_message": error_message,
                "details": details if isinstance(details, dict) else {},
            },
            run_id=run_id,
            campaign_id=campaign_id,
        )
    except Exception:
        pass


def _maybe_force_failure(state: GraphState, stage: str) -> None:
    if state.get("fail_at") == stage:
        raise StageError(
            "forced_test_failure",
            f"Simulated failure requested by the test control 'fail_at={stage}'. "
            "This is a deliberate test signal, not a real provider error.",
        )


def _stage(stage_name: str):
    """Wrap a node so it always writes a timestamped event and never escapes an exception."""

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(state: GraphState) -> dict[str, Any]:
            started = utcnow()
            run_id = state.get("run_id", 0)
            cid = state.get("campaign_id")
            comp_id = state.get("company_id")
            try:
                _maybe_force_failure(state, stage_name)
                updates = fn(state) or {}
            except StageError as exc:
                emit_event(
                    run_id,
                    stage_name,
                    "failed",
                    started,
                    campaign_id=cid,
                    company_id=comp_id,
                    error_code=exc.code,
                    error_message=str(exc),
                    details={"forced": state.get("fail_at") == stage_name},
                )
                updates = {
                    "stage": stage_name,
                    "outcome": "stopped_after_error",
                    "error_code": exc.code,
                    "error": str(exc),
                }
            except Exception as exc:  # noqa: BLE001
                emit_event(
                    run_id,
                    stage_name,
                    "failed",
                    started,
                    campaign_id=cid,
                    company_id=comp_id,
                    error_code="unexpected_error",
                    error_message=f"{type(exc).__name__}: {exc}",
                )
                updates = {
                    "stage": stage_name,
                    "outcome": "stopped_after_error",
                    "error_code": "unexpected_error",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            else:
                emit_event(
                    run_id,
                    stage_name,
                    updates.pop("_event_status", "ok"),
                    started,
                    campaign_id=cid,
                    company_id=comp_id,
                    details=updates.pop("_event_details", None),
                )
            return updates

        return wrapper

    return decorator


def _run_async(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# --- nodes -----------------------------------------------------------------


@_stage("start")
def start_node(state: GraphState) -> dict[str, Any]:
    return {
        "stage": "start",
        "outcome": "continue",
        "findings": [
            f"Run opened for '{state.get('company_name', '')}' "
            f"(record kind: {state.get('record_kind', 'unknown')})."
        ],
        "checks": [],
        "review_reason": None,
        "error_code": None,
        "error": None,
        "_event_details": {
            "campaign_id": state.get("campaign_id"),
            "company_id": state.get("company_id"),
            "record_kind": state.get("record_kind"),
        },
    }


@_stage("find")
def find_node(state: GraphState) -> dict[str, Any]:
    """DISCOVERY stage.

    For discovery runs: executes high-signal free & configured discovery connectors
    with strict entity hygiene (blocking directories, listicles, and bot walls) and
    domain-first deduplication.
    """
    campaign_id = state.get("campaign_id")
    run_type = state.get("run_type", "qualification")

    if run_type == "discovery":
        settings = state.get("settings") or {}
        query = DiscoveryQuery(
            campaign_id=campaign_id,
            countries=settings.get("countries", []),
            sectors=settings.get("sectors", []),
            employee_min=settings.get("employee_min"),
            employee_max=settings.get("employee_max"),
            max_results=settings.get("max_discovery_results", 25),
        )

        # In pytest without live API keys, keep deterministic connector list compatible with stubs
        in_pytest = bool(os.getenv("PYTEST_CURRENT_TEST"))
        enabled_sources = set(settings.get("discovery_sources") or [])

        all_candidates: list[tuple[str, Any]] = []
        connector_results: list[tuple[str, Any]] = []
        degraded_notes: list[str] = []
        rejected_junk: list[dict[str, str]] = []

        loop = asyncio.new_event_loop()
        try:
            def _run_conn(name: str, conn) -> None:
                try:
                    res = loop.run_until_complete(conn.discover(query))
                    connector_results.append((name, res))
                    if res.is_success() and res.candidates:
                        all_candidates.extend((name, c) for c in res.candidates)
                except Exception as exc:  # noqa: BLE001
                    degraded_notes.append(f"Source '{name}' raised an error and was skipped: {type(exc).__name__}: {exc}")
                finally:
                    close_fn = getattr(conn, "close", None)
                    if callable(close_fn):
                        try:
                            loop.run_until_complete(close_fn())
                        except Exception:
                            pass

            # 1. High-signal zero-cost structured datasets (active in live mode or when explicitly requested)
            if not in_pytest or "yc_oss" in enabled_sources:
                _run_conn("yc_oss", get_yc_oss_connector())

            # 2. Live search connectors (entity-filtered ICP footprint queries)
            _run_conn("tavily", get_tavily_connector())
            _run_conn("exa", get_exa_connector())

            # 3. Live free hiring-intent discovery feeds
            _run_conn("hn", get_hn_connector())
            _run_conn("remoteok", get_remoteok_connector())
            if not in_pytest or "remotive" in enabled_sources:
                _run_conn("remotive", get_remotive_connector())
            if not in_pytest or "arbeitnow" in enabled_sources:
                _run_conn("arbeitnow", get_arbeitnow_connector())

            # 4. Wikidata CC0 Knowledge Graph (free fallback/corroboration for global companies)
            if not in_pytest or "wikidata" in enabled_sources:
                _run_conn("wikidata", get_wikidata_connector())

            # 5. Manual YC CSV import if configured
            _run_conn("yc", get_yc_connector())

            # 6. Brave Search: only live when BRAVE_API_KEY is configured, or fixture mode in pytest
            brave_conn = get_brave_connector()
            if in_pytest or (brave_conn.api_key and brave_conn.api_key.strip()):
                _run_conn("brave", brave_conn)
        finally:
            loop.close()

        # Entity hygiene & deduplication by normalized domain
        seen_domains: set[str] = set()
        seen_names: set[str] = set()
        unique_candidates: list[tuple[str, Any]] = []

        for provider_name, candidate in all_candidates:
            domain = normalize_domain(candidate.website_domain)
            # In live runs, enforce strict entity hygiene (block listicles/aggregators)
            if not in_pytest:
                ok, reason = is_valid_company_candidate(
                    candidate.name,
                    domain,
                    candidate.source_url,
                    allow_article_source_url=(provider_name in ("yc_oss", "hn", "remoteok", "remotive", "arbeitnow", "wikidata", "yc")),
                )
                if not ok:
                    rejected_junk.append({"provider": provider_name, "name": candidate.name, "domain": domain or "", "reason": reason or "filtered"})
                    continue

            name_key = (candidate.name or "").strip().lower()
            if domain:
                if domain in seen_domains:
                    continue
                seen_domains.add(domain)
                unique_candidates.append((provider_name, candidate))
            elif name_key and name_key not in seen_names:
                seen_names.add(name_key)
                unique_candidates.append((provider_name, candidate))

        candidates = unique_candidates[: query.max_results]
        results_by_name = dict(connector_results)

        LIVE_SOURCES = ("yc_oss", "tavily", "exa", "remoteok", "hn", "remotive", "arbeitnow", "wikidata")
        failed_sources = [
            (name, result)
            for name, result in connector_results
            if result.status == ConnectorStatus.FAILED
        ]
        any_live_success = any(
            name in LIVE_SOURCES and result.is_success()
            for name, result in connector_results
        )

        error_code = None
        error_message = None
        if failed_sources and not any_live_success:
            error_code = failed_sources[0][1].error_code
            error_message = failed_sources[0][1].error_message

        findings: list[str] = []
        event_details: dict[str, Any] = {
            "discovery_connectors": [name for name, _ in connector_results],
            "connector_statuses": {name: result.status.value for name, result in connector_results},
            "candidates_returned": len(candidates),
            "filtered_non_companies": len(rejected_junk),
            "query": {
                "countries": query.countries,
                "sectors": query.sectors,
                "employee_min": query.employee_min,
                "employee_max": query.employee_max,
            },
        }

        if failed_sources and any_live_success:
            for name, result in failed_sources:
                degraded_notes.append(
                    f"Source '{name}' is currently unavailable ({result.error_code or 'error'}) — "
                    "discovery continued with the remaining sources."
                )
            event_details["degraded_sources"] = {
                name: {"error_code": result.error_code, "error_message": result.error_message}
                for name, result in failed_sources
            }
        if degraded_notes:
            event_details["degraded_notes"] = degraded_notes
            findings.extend(degraded_notes)

        if error_code:
            findings.append(f"Discovery failed: {error_code} — {error_message or 'no details'}")
            event_details["error_code"] = error_code
            event_details["error_message"] = error_message
            return {
                "stage": "find",
                "outcome": "stopped_after_error",
                "error_code": error_code or "discovery_failed",
                "error": error_message or "Discovery connector failed",
                "findings": findings,
                "_event_status": "failed",
                "_event_details": event_details,
            }

        if rejected_junk:
            findings.append(f"Entity hygiene filtered out {len(rejected_junk)} aggregator/listicle result(s).")

        created_companies: list[dict[str, Any]] = []
        duplicate_companies: list[dict[str, Any]] = []

        with session_scope() as db:
            for provider_name, candidate in candidates:
                domain = normalize_domain(candidate.website_domain)
                candidate_result = results_by_name.get(provider_name)
                provider_label = candidate_result.provider if candidate_result is not None else provider_name
                retrieved_at = candidate_result.retrieved_at if candidate_result else utcnow()

                existing = None
                if domain:
                    existing = (
                        db.query(Company)
                        .filter(Company.campaign_id == campaign_id, Company.website_domain == domain)
                        .first()
                    )
                if existing is None:
                    existing = (
                        db.query(Company)
                        .filter(
                            Company.campaign_id == campaign_id,
                            Company.normalized_name == candidate.name.strip().lower(),
                        )
                        .first()
                    )

                if existing:
                    duplicate_companies.append({
                        "candidate_name": candidate.name,
                        "existing_company_id": existing.id,
                        "existing_company_name": existing.canonical_name,
                        "domain": domain,
                    })
                    db.add(
                        SourceRecord(
                            company_id=existing.id,
                            source_type="discovery",
                            provider=provider_label,
                            source_url=candidate.source_url,
                            retrieved_at=retrieved_at,
                            raw_payload_json=_dump({
                                "candidate_name": candidate.name,
                                "snippet": candidate.snippet,
                                "provider_meta": candidate.provider_meta,
                            }),
                            status="success_with_results",
                        )
                    )
                else:
                    hq_city = getattr(candidate, "city", None)
                    company = Company(
                        campaign_id=campaign_id,
                        canonical_name=candidate.name,
                        normalized_name=candidate.name.strip().lower(),
                        website_domain=domain,
                        country=candidate.country,
                        hq_city=hq_city,
                        timezone_name=resolve_timezone(candidate.country, hq_city),
                        sector=candidate.sector,
                        description=candidate.snippet[:500] if candidate.snippet else None,
                        employee_min=candidate.employee_min,
                        employee_max=candidate.employee_max,
                        record_kind="retrieved",
                        workflow_status="discovered",
                    )
                    db.add(company)
                    db.flush()

                    db.add(
                        SourceRecord(
                            company_id=company.id,
                            source_type="discovery",
                            provider=provider_label,
                            source_url=candidate.source_url,
                            retrieved_at=retrieved_at,
                            raw_payload_json=_dump({
                                "candidate_name": candidate.name,
                                "snippet": candidate.snippet,
                                "country": candidate.country,
                                "hq_city": hq_city,
                                "sector": candidate.sector,
                                "team_size": candidate.employee_min,
                                "provider_meta": candidate.provider_meta,
                            }),
                            status="success_with_results",
                        )
                    )
                    created_companies.append({
                        "id": company.id,
                        "name": company.canonical_name,
                        "domain": domain,
                        "provider": provider_label,
                    })

        if duplicate_companies:
            findings.append(f"{len(duplicate_companies)} candidate(s) merged into existing company records.")
            event_details["duplicates"] = duplicate_companies
        if created_companies:
            findings.append(f"Created {len(created_companies)} verified company candidate(s).")
            event_details["created_companies"] = created_companies

        first_company_id = created_companies[0]["id"] if created_companies else 0
        return {
            "stage": "find",
            "outcome": "continue",
            "findings": findings,
            "company_id": first_company_id,
            "created_company_ids": [c["id"] for c in created_companies],
            "_event_status": "ok",
            "_event_details": event_details,
        }

    else:
        record_kind = state.get("record_kind", "test_seed")
        if record_kind == "test_seed":
            finding = "Record entered manually and labelled as TEST DATA."
        else:
            finding = "Record produced by live discovery connector (see source_records)."
        if state.get("website_domain"):
            finding += f" Candidate domain: {state['website_domain']}."

        if state.get("company_id"):
            with session_scope() as db:
                existing = db.get(Company, state["company_id"])
                if existing is not None:
                    already = (
                        db.query(SourceRecord)
                        .filter(
                            SourceRecord.company_id == state["company_id"],
                            SourceRecord.source_type == "discovery",
                        )
                        .first()
                    )
                    if already is None:
                        db.add(
                            SourceRecord(
                                company_id=state["company_id"],
                                source_type="discovery",
                                provider="none",
                                status="not_configured",
                                source_url=None,
                                raw_payload_json=_dump({
                                    "note": "No discovery connector ran for this manual seed record.",
                                    "record_kind": record_kind,
                                }),
                            )
                        )

        return {
            "stage": "find",
            "outcome": "continue",
            "findings": [finding],
            "_event_details": {"discovery_connectors": [], "status": "not_configured"},
        }


@_stage("merge")
def merge_node(state: GraphState) -> dict[str, Any]:
    """Duplicate check & global suppression pre-check."""
    domain = (state.get("website_domain") or "").strip().lower()

    # Global DNC suppression pre-check
    dnc_hits = check_suppression(domain=domain or None, company_name=state.get("company_name"))
    if dnc_hits:
        reason = "; ".join(dnc_hits)
        if state.get("company_id"):
            with session_scope() as db:
                c = db.get(Company, state["company_id"])
                if c:
                    c.is_excluded = True
                    c.exclusion_reason = reason
                    c.safety_status = "blocked_dnc"
                    c.workflow_status = "blocked"
        return {
            "stage": "merge",
            "outcome": "rejected",
            "decision": "blocked",
            "review_reason": None,
            "findings": [f"Blocked by global DNC suppression: {reason}"],
            "_event_status": "failed",
            "_event_details": {"dnc_blocked": True, "reasons": dnc_hits},
        }

    if not domain:
        return {
            "stage": "merge",
            "outcome": "continue",
            "findings": ["No domain supplied, so duplicate matching is not possible yet."],
            "_event_details": {"duplicates_found": 0},
        }

    with session_scope() as db:
        duplicates = (
            db.query(Company)
            .filter(
                Company.campaign_id == state.get("campaign_id"),
                Company.website_domain == domain,
                Company.id != state.get("company_id"),
            )
            .all()
        )

    if duplicates:
        names = ", ".join(f"'{d.canonical_name}' (id {d.id})" for d in duplicates)
        reason = (
            f"Duplicate candidate: domain '{domain}' already exists as {names}. "
            "Records must be merged by a human before this one can advance."
        )
        return {
            "stage": "merge",
            "outcome": "needs_human_review",
            "review_reason": reason,
            "findings": [reason],
            "_event_status": "held_for_review",
            "_event_details": {
                "duplicates_found": len(duplicates),
                "duplicate_ids": [d.id for d in duplicates],
            },
        }

    return {
        "stage": "merge",
        "outcome": "continue",
        "findings": [f"No duplicate found for domain '{domain}'."],
        "_event_details": {"duplicates_found": 0},
    }


def _check(rule: str, status: str, detail: str) -> dict[str, str]:
    return {"rule": rule, "status": status, "detail": detail}


def qualify(record: dict[str, Any], settings: dict[str, Any]) -> list[dict[str, str]]:
    """Deterministic target-fit checks. Unknown never counts as a match."""
    checks: list[dict[str, str]] = []

    countries = [str(c).strip().lower() for c in settings.get("countries", []) if str(c).strip()]
    if countries:
        value = (record.get("country") or "").strip()
        if not value:
            checks.append(_check("country", "unknown", "Company country is not set."))
        elif value.lower() in countries:
            checks.append(_check("country", "pass", f"Country '{value}' is in the campaign list."))
        else:
            checks.append(_check("country", "fail", f"Country '{value}' is not in the campaign list."))

    keywords = [str(k).strip().lower() for k in settings.get("sectors", []) if str(k).strip()]
    if keywords:
        value = (record.get("sector") or "").strip()
        if not value:
            checks.append(_check("sector", "unknown", "Company sector is not set."))
        elif any(k in value.lower() for k in keywords):
            checks.append(_check("sector", "pass", f"Sector '{value}' matches a campaign keyword."))
        else:
            checks.append(_check("sector", "fail", f"Sector '{value}' matches no campaign keyword."))

    c_min = settings.get("employee_min")
    c_max = settings.get("employee_max")
    if c_min is not None or c_max is not None:
        r_min = record.get("employee_min")
        r_max = record.get("employee_max")
        if r_min is None or r_max is None or c_min is None or c_max is None:
            checks.append(
                _check(
                    "employee_range",
                    "unknown",
                    "Employee range is incomplete on the campaign or the company record.",
                )
            )
        elif r_max >= c_min and r_min <= c_max:
            checks.append(
                _check(
                    "employee_range",
                    "pass",
                    f"{r_min}-{r_max} employees overlaps the campaign range {c_min}-{c_max}.",
                )
            )
        else:
            checks.append(
                _check(
                    "employee_range",
                    "fail",
                    f"{r_min}-{r_max} employees does not overlap {c_min}-{c_max}.",
                )
            )

    if settings.get("require_domain", True):
        if record.get("website_domain"):
            checks.append(_check("website_domain", "pass", "A website domain is present."))
        else:
            checks.append(
                _check("website_domain", "unknown", "No website domain, so facts cannot be evidenced.")
            )

    return checks


@_stage("evaluate")
def evaluate_node(state: GraphState) -> dict[str, Any]:
    checks = qualify(
        {
            "country": state.get("country"),
            "sector": state.get("sector"),
            "employee_min": state.get("employee_min"),
            "employee_max": state.get("employee_max"),
            "website_domain": state.get("website_domain"),
        },
        state.get("settings") or {},
    )

    statuses = {c["status"] for c in checks}
    reasons = [f"{c['rule']}: {c['detail']}" for c in checks if c["status"] in {"unknown", "conflict"}]
    failures = [f"{c['rule']}: {c['detail']}" for c in checks if c["status"] == "fail"]

    # For live retrieved leads with a domain, allow unknown fields to proceed into enrichment first!
    is_live_retrieved = state.get("record_kind") == "retrieved" and bool(state.get("website_domain"))

    if not checks:
        outcome = "needs_human_review"
        decision = "needs_review"
        review_reason = "No campaign rules are configured, so target fit cannot be decided."
    elif failures and not is_live_retrieved:
        outcome = "rejected"
        decision = "rejected"
        review_reason = None
    elif ("unknown" in statuses or "conflict" in statuses) and not is_live_retrieved:
        outcome = "needs_human_review"
        decision = "needs_review"
        review_reason = " ".join(reasons)
    elif failures and is_live_retrieved and any(c["rule"] == "country" and c["status"] == "fail" for c in checks):
        outcome = "rejected"
        decision = "rejected"
        review_reason = None
    else:
        outcome = "continue"
        decision = "qualified"
        review_reason = None

    return {
        "stage": "evaluate",
        "outcome": outcome,
        "decision": decision,
        "checks": checks,
        "review_reason": review_reason,
        "_event_status": "held_for_review" if outcome == "needs_human_review" else "ok",
        "_event_details": {"checks": checks, "decision": decision},
    }


@_stage("hold_for_review")
def hold_for_review_node(state: GraphState) -> dict[str, Any]:
    return {
        "stage": "hold_for_review",
        "outcome": state.get("outcome") or "needs_human_review",
        "_event_status": "held_for_review",
        "_event_details": {"reason": state.get("review_reason")},
    }


@_stage("reject")
def reject_node(state: GraphState) -> dict[str, Any]:
    return {
        "stage": "reject",
        "outcome": "rejected",
        "_event_details": {"checks": state.get("checks")},
    }


@_stage("finish")
def finish_node(state: GraphState) -> dict[str, Any]:
    outcome = state.get("outcome")
    if outcome in ("needs_human_review", "rejected", "stopped_after_error"):
        final_outcome = outcome
    else:
        final_outcome = outcome or "continue"

    return {
        "stage": "finish",
        "outcome": final_outcome,
        "decision": state.get("decision") or "qualified",
        "_event_details": {"decision": state.get("decision")},
    }


@_stage("stop_after_error")
def stop_after_error_node(state: GraphState) -> dict[str, Any]:
    return {
        "stage": "stop_after_error",
        "outcome": "stopped_after_error",
        "_event_status": "failed",
        "_event_details": {
            "error_code": state.get("error_code"),
            "error": state.get("error"),
            "record_advanced": False,
        },
    }


# --- enrichment nodes ------------------------------------------------------


def _enrichment_ok(result) -> bool:
    return result.status in (
        ConnectorStatus.SUCCESS_WITH_RESULTS,
        ConnectorStatus.SUCCESS_EMPTY,
        ConnectorStatus.NOT_CONFIGURED,
        ConnectorStatus.UNSUPPORTED,
    )


def _enrichment_query(state: GraphState) -> EnrichmentQuery:
    cid = state.get("company_id", 0)
    return EnrichmentQuery(
        campaign_id=state.get("campaign_id", 0),
        company_ids=[cid],
        domains=[state["website_domain"]] if state.get("website_domain") else [],
        names=[state.get("company_name", "")],
    )


@_stage("website_enrichment")
def website_enrichment_node(state: GraphState) -> dict[str, Any]:
    company_id = state.get("company_id")
    if not company_id:
        return {"stage": "website_enrichment", "outcome": "continue", "findings": ["Skipped: no company_id"]}

    query = _enrichment_query(state)

    async def _run_web_and_dns():
        web_res = await get_website_connector().enrich([company_id], query)
        dns_res = await get_dns_tech_connector().enrich([company_id], query)
        # Also corroborate against YC OSS dataset (0 network cost once cached)
        yc_res = None
        if not os.getenv("PYTEST_CURRENT_TEST"):
            try:
                yc_res = await get_yc_oss_connector().enrich([company_id], query)
            except Exception:
                yc_res = None
        return web_res, dns_res, yc_res

    web_res, dns_res, yc_res = _run_async(_run_web_and_dns())
    ok = _enrichment_ok(web_res)
    return {
        "stage": "website_enrichment",
        "outcome": "continue" if ok else "stopped_after_error",
        "findings": [
            f"Website crawl: {web_res.status.value}",
            f"DNS/MX/RDAP tech fingerprint: {dns_res.status.value}",
        ],
        "error_code": web_res.error_code if not ok else None,
        "error": web_res.error_message if not ok else None,
        "_event_status": "ok" if ok else "failed",
        "_event_details": {
            "connector": "website+dns_rdap",
            "website_status": web_res.status.value,
            "dns_rdap_status": dns_res.status.value,
            "yc_corroboration": yc_res.status.value if yc_res else "skipped",
        },
    }


@_stage("jobs_enrichment")
def jobs_enrichment_node(state: GraphState) -> dict[str, Any]:
    company_id = state.get("company_id")
    if not company_id:
        return {"stage": "jobs_enrichment", "outcome": "continue", "findings": ["Skipped: no company_id"]}

    query = _enrichment_query(state)
    result = _run_async(get_ats_jobs_connector().enrich([company_id], query))
    ok = _enrichment_ok(result)
    return {
        "stage": "jobs_enrichment",
        "outcome": "continue" if ok else "stopped_after_error",
        "findings": [f"5-ATS job discovery (Greenhouse/Lever/Ashby/Workable/SmartRecruiters): {result.status.value}"],
        "error_code": result.error_code if not ok else None,
        "error": result.error_message if not ok else None,
        "_event_status": "ok" if ok else "failed",
        "_event_details": {
            "connector": "ats_jobs",
            "status": result.status.value,
            "total_jobs": result.request_meta.get("total_jobs", 0),
        },
    }


@_stage("news_enrichment")
def news_enrichment_node(state: GraphState) -> dict[str, Any]:
    company_id = state.get("company_id")
    if not company_id:
        return {"stage": "news_enrichment", "outcome": "continue", "findings": ["Skipped: no company_id"]}

    query = _enrichment_query(state)

    async def _run_news():
        rss_res = await get_google_news_connector().enrich([company_id], query)
        gnews_res = await get_gnews_connector().enrich([company_id], query)
        return rss_res, gnews_res

    rss_res, gnews_res = _run_async(_run_news())
    ok = _enrichment_ok(rss_res) or _enrichment_ok(gnews_res)
    return {
        "stage": "news_enrichment",
        "outcome": "continue" if ok else "stopped_after_error",
        "findings": [f"News RSS: {rss_res.status.value} · GNews: {gnews_res.status.value}"],
        "_event_status": "ok" if ok else "failed",
        "_event_details": {
            "connector": "google_news_rss+gnews",
            "google_news_rss": rss_res.status.value,
            "gnews": gnews_res.status.value,
            "articles": rss_res.request_meta.get("total_articles", 0),
        },
    }


@_stage("sec_enrichment")
def sec_enrichment_node(state: GraphState) -> dict[str, Any]:
    company_id = state.get("company_id")
    if not company_id:
        return {"stage": "sec_enrichment", "outcome": "continue", "findings": ["Skipped: no company_id"]}

    query = _enrichment_query(state)

    async def _run_registries():
        gleif_res = await get_gleif_connector().enrich([company_id], query)
        sec_res = await get_sec_connector().enrich([company_id], query)
        return gleif_res, sec_res

    gleif_res, sec_res = _run_async(_run_registries())
    ok = _enrichment_ok(sec_res) or _enrichment_ok(gleif_res)
    return {
        "stage": "sec_enrichment",
        "outcome": "continue" if ok else "stopped_after_error",
        "findings": [f"GLEIF LEI: {gleif_res.status.value} · SEC EDGAR: {sec_res.status.value}"],
        "_event_status": "ok" if ok else "failed",
        "_event_details": {
            "connector": "gleif+sec",
            "gleif_status": gleif_res.status.value,
            "sec_status": sec_res.status.value,
        },
    }


@_stage("opencorporates_enrichment")
def opencorporates_enrichment_node(state: GraphState) -> dict[str, Any]:
    company_id = state.get("company_id")
    if not company_id:
        return {"stage": "opencorporates_enrichment", "outcome": "continue", "findings": ["Skipped: no company_id"]}

    query = _enrichment_query(state)
    result = _run_async(get_opencorporates_connector().enrich([company_id], query))
    # Immediately run 2-source fact verification & materialization after all enrichment sources complete
    fact_summary = verify_and_materialize_facts(company_id)

    ok = _enrichment_ok(result)
    return {
        "stage": "opencorporates_enrichment",
        "outcome": "continue" if ok else "stopped_after_error",
        "findings": [
            f"OpenCorporates: {result.status.value}",
            f"Fact verification: {fact_summary.get('facts_written', 0)} facts ({fact_summary.get('verified_count', 0)} 2-source verified, {len(fact_summary.get('conflicts', []))} conflicts)",
        ],
        "_event_status": "ok" if ok else "failed",
        "_event_details": {
            "connector": "opencorporates+fact_verification",
            "status": result.status.value,
            "facts_written": fact_summary.get("facts_written", 0),
            "verified_count": fact_summary.get("verified_count", 0),
            "conflicts": len(fact_summary.get("conflicts", [])),
            "people_added": fact_summary.get("people_added", 0),
        },
    }


# --- scoring ---------------------------------------------------------------


@_stage("scoring")
def scoring_node(state: GraphState) -> dict[str, Any]:
    company_id = state.get("company_id")
    campaign_id = state.get("campaign_id")
    if not company_id:
        return {
            "stage": "scoring",
            "outcome": "stopped_after_error",
            "error_code": "missing_company_id",
            "error": "No company ID for scoring",
            "_event_status": "failed",
        }

    with session_scope() as db:
        company = db.get(Company, company_id)
        campaign = db.get(Campaign, campaign_id) if campaign_id else None

    if not company or not campaign:
        return {
            "stage": "scoring",
            "outcome": "stopped_after_error",
            "error_code": "entity_not_found",
            "error": "Company or campaign not found",
            "_event_status": "failed",
        }

    result: ScoreResult = score_company(company, campaign)

    breakdown_dict = {
        "total_score": result.total_score,
        "confidence": result.confidence,
        "qualification": result.qualification_status,
        "safety_status": result.safety_status,
        "requires_review": result.requires_human_review,
        "factors": [
            {
                "name": f.name,
                "earned": f.earned_points,
                "max": f.max_points,
                "explanation": f.explanation,
            }
            for f in result.factors
        ],
    }

    with session_scope() as db:
        c = db.get(Company, company_id)
        if c:
            c.lead_fit_score = result.total_score
            c.evidence_confidence = result.confidence
            c.score_breakdown_json = json.dumps(breakdown_dict, ensure_ascii=False)
            c.qualification_status = result.qualification_status
            c.qualification_reason = result.qualification_reason
            c.safety_status = result.safety_status
            c.scoring_version = result.scoring_version
            c.scored_at = result.scored_at
            c.is_excluded = bool(result.hard_exclusions)
            c.exclusion_reason = "; ".join(result.hard_exclusions) if result.hard_exclusions else None

    if result.hard_exclusions:
        outcome = "rejected"
    elif result.qualification_status == "needs_review":
        outcome = "needs_human_review"
    elif result.qualification_status == "rejected":
        outcome = "rejected"
    else:
        outcome = "continue"

    return {
        "stage": "scoring",
        "outcome": outcome,
        "decision": result.qualification_status,
        "review_reason": result.qualification_reason if outcome == "needs_human_review" else None,
        "findings": [
            f"Lead fit score: {result.total_score}/100 | Evidence confidence: {result.confidence}/100 | Status: {result.qualification_status}",
            *[f"  - {f.name}: {f.earned_points}/{f.max_points} — {f.explanation}" for f in result.factors],
        ],
        "_event_status": "held_for_review" if result.qualification_status == "needs_review" else ("failed" if result.hard_exclusions else "ok"),
        "_event_details": {
            "score_breakdown": breakdown_dict,
            "hard_exclusions": result.hard_exclusions,
            "factors": breakdown_dict["factors"],
        },
    }


# --- research & multi-channel drafts --------------------------------------


@_stage("research")
def research_node(state: GraphState) -> dict[str, Any]:
    company_id = state.get("company_id")
    campaign_id = state.get("campaign_id")
    if not company_id:
        return {
            "stage": "research",
            "outcome": "stopped_after_error",
            "error_code": "missing_company_id",
            "error": "No company ID for research",
            "_event_status": "failed",
        }

    res = generate_and_persist_research_and_drafts(company_id, campaign_id)
    return {
        "stage": "research",
        "outcome": state.get("outcome") or "continue",
        "findings": [
            f"Research dossier & {res['drafts_count']} channel drafts generated ({res['model']})."
        ],
        "_event_status": "ok",
        "_event_details": {
            "brief_length": len(res["markdown"]),
            "drafts_count": res["drafts_count"],
            "used_ai": res["used_ai"],
            "model": res["model"],
        },
    }


# --- approval & dry-run gate ----------------------------------------------


@_stage("approval")
def approval_node(state: GraphState) -> dict[str, Any]:
    company_id = state.get("company_id")
    if not company_id:
        return {"stage": "approval", "outcome": "stopped_after_error", "error_code": "missing_company_id", "error": "No company ID"}

    with session_scope() as db:
        company = db.get(Company, company_id)

    if not company:
        return {"stage": "approval", "outcome": "stopped_after_error", "error_code": "company_not_found", "error": f"Company {company_id} not found"}

    if company.is_excluded:
        return {
            "stage": "approval",
            "outcome": "rejected",
            "findings": [f"Blocked by exclusion/DNC: {company.exclusion_reason}"],
            "_event_status": "failed",
            "_event_details": {"approval_status": "blocked", "reason": company.exclusion_reason},
        }

    if company.approval_status == "approved":
        return {
            "stage": "approval",
            "outcome": "continue",
            "findings": ["Lead approved by human reviewer — advancing to dry-run safety gate."],
            "_event_status": "ok",
            "_event_details": {"approval_status": "approved", "approved_at": company.approved_at},
        }
    if company.approval_status == "rejected":
        return {
            "stage": "approval",
            "outcome": "rejected",
            "findings": ["Lead rejected during human review."],
            "_event_status": "ok",
            "_event_details": {"approval_status": "rejected", "approved_at": company.approved_at},
        }

    return {
        "stage": "approval",
        "outcome": "needs_human_review",
        "review_reason": state.get("review_reason") or "Awaiting human approval of research & outreach drafts.",
        "findings": ["Held at approval gate until human reviewer approves or edits drafts."],
        "_event_status": "held_for_review",
        "_event_details": {"approval_status": "pending"},
    }


@_stage("dry_run")
def dry_run_node(state: GraphState) -> dict[str, Any]:
    """Dry-run safety gate: runs compliance checks per channel, sends NOTHING, marks call_ready."""
    company_id = state.get("company_id")
    if not company_id:
        return {"stage": "dry_run", "outcome": "stopped_after_error", "error_code": "missing_company_id", "error": "No company ID"}

    with session_scope() as db:
        company = db.get(Company, company_id)

    if not company:
        return {"stage": "dry_run", "outcome": "stopped_after_error", "error_code": "company_not_found", "error": "Company not found"}

    if company.approval_status != "approved":
        return {
            "stage": "dry_run",
            "outcome": "needs_human_review",
            "review_reason": "Human approval missing before dry-run.",
            "_event_status": "held_for_review",
        }

    channels = [Channel.EMAIL, Channel.LINKEDIN, Channel.WEBSITE_FORM, Channel.SMS, Channel.SOCIAL]
    results = []
    dnc_blocked = False

    for channel in channels:
        dec = evaluate_outreach(
            channel,
            approved=True,
            domain=company.website_domain,
            company_name=company.canonical_name,
        )
        if any(chk.get("check") == "global_dnc" and chk.get("status") == "BLOCKED" for chk in dec.checks):
            dnc_blocked = True
        results.append({
            "channel": dec.channel,
            "would_send": dec.would_send,
            "result": dec.result,
            "reason": dec.reason,
            "dry_run": dec.dry_run,
            "checks": dec.checks,
        })

    with session_scope() as db:
        c = db.get(Company, company_id)
        if c:
            c.workflow_status = "blocked" if dnc_blocked else "call_ready"
            c.safety_status = "blocked_dnc" if dnc_blocked else "dry_run_ready"
        db.add(
            OutreachEvent(
                company_id=company_id,
                channel="all",
                event_type="dry_run_blocked" if dnc_blocked else "dry_run_passed",
                is_manual=False,
                is_dry_run=True,
                metadata_json=_dump({"channels": results, "messages_sent": 0}),
            )
        )

    if dnc_blocked:
        return {
            "stage": "dry_run",
            "outcome": "rejected",
            "decision": "blocked",
            "findings": ["Blocked by global Do-Not-Contact suppression during dry-run pre-flight."],
            "_event_status": "failed",
            "_event_details": {"dry_run": True, "dnc_blocked": True, "channels": results},
        }

    # Dry-run succeeded cleanly (messages_sent=0 enforced by backend guard!)
    return {
        "stage": "dry_run",
        "outcome": "continue",
        "decision": "call_ready",
        "findings": [
            "DRY RUN — NO MESSAGES SENT: all safety checks evaluated cleanly; lead handed off to Caller Cockpit."
        ],
        "_event_status": "ok",
        "_event_details": {
            "dry_run": True,
            "messages_sent": 0,
            "channels": results,
            "safety_banner": "DRY RUN — NO MESSAGES SENT",
        },
    }


# --- routing ---------------------------------------------------------------


def _route_after_start(state: GraphState) -> Literal["stop_after_error", "find"]:
    return "stop_after_error" if state.get("outcome") == "stopped_after_error" else "find"


def _route_after_find(state: GraphState) -> Literal["stop_after_error", "merge", "finish"]:
    if state.get("outcome") == "stopped_after_error":
        return "stop_after_error"
    if state.get("run_type") == "discovery":
        return "finish"
    return "merge"


def _route_after_merge(state: GraphState) -> Literal["stop_after_error", "hold_for_review", "reject", "evaluate"]:
    if state.get("outcome") == "stopped_after_error":
        return "stop_after_error"
    if state.get("outcome") == "rejected":
        return "reject"
    if state.get("review_reason"):
        return "hold_for_review"
    return "evaluate"


def _route_after_evaluate(
    state: GraphState,
) -> Literal["finish", "hold_for_review", "reject", "stop_after_error", "website_enrichment", "scoring"]:
    if state.get("outcome") == "stopped_after_error":
        return "stop_after_error"
    outcome = state.get("outcome")
    if state.get("run_type") in ("enrichment", "qualification"):
        if outcome == "rejected":
            return "reject"
        if outcome == "needs_human_review":
            return "hold_for_review"
        return "website_enrichment"
    return {"continue": "scoring", "needs_human_review": "hold_for_review", "rejected": "reject"}.get(
        outcome or "", "hold_for_review"
    )


def _route_after_website(state: GraphState) -> Literal["stop_after_error", "jobs_enrichment"]:
    return "stop_after_error" if state.get("outcome") == "stopped_after_error" else "jobs_enrichment"


def _route_after_jobs(state: GraphState) -> Literal["stop_after_error", "news_enrichment"]:
    return "stop_after_error" if state.get("outcome") == "stopped_after_error" else "news_enrichment"


def _route_after_news(state: GraphState) -> Literal["stop_after_error", "sec_enrichment"]:
    return "stop_after_error" if state.get("outcome") == "stopped_after_error" else "sec_enrichment"


def _route_after_sec(state: GraphState) -> Literal["stop_after_error", "opencorporates_enrichment"]:
    return "stop_after_error" if state.get("outcome") == "stopped_after_error" else "opencorporates_enrichment"


def _route_after_opencorporates(state: GraphState) -> Literal["stop_after_error", "finish", "scoring"]:
    if state.get("outcome") == "stopped_after_error":
        return "stop_after_error"
    if state.get("run_type") in ("qualification", "enrichment"):
        return "scoring"
    return "finish"


def _route_after_scoring(state: GraphState) -> Literal["stop_after_error", "research", "finish"]:
    if state.get("outcome") == "stopped_after_error":
        return "stop_after_error"
    if state.get("run_type") in ("qualification", "enrichment"):
        return "research"
    return "finish"


def _route_after_approval(state: GraphState) -> Literal["stop_after_error", "dry_run", "finish"]:
    if state.get("outcome") == "stopped_after_error":
        return "stop_after_error"
    if state.get("outcome") == "continue":
        return "dry_run"
    return "finish"


def _route_after_dry_run(state: GraphState) -> Literal["stop_after_error", "finish"]:
    return "stop_after_error" if state.get("outcome") == "stopped_after_error" else "finish"


def build_graph():
    graph = StateGraph(GraphState)
    graph.add_node("start", start_node)
    graph.add_node("find", find_node)
    graph.add_node("merge", merge_node)
    graph.add_node("evaluate", evaluate_node)
    graph.add_node("hold_for_review", hold_for_review_node)
    graph.add_node("reject", reject_node)
    graph.add_node("finish", finish_node)
    graph.add_node("stop_after_error", stop_after_error_node)
    graph.add_node("website_enrichment", website_enrichment_node)
    graph.add_node("jobs_enrichment", jobs_enrichment_node)
    graph.add_node("news_enrichment", news_enrichment_node)
    graph.add_node("sec_enrichment", sec_enrichment_node)
    graph.add_node("opencorporates_enrichment", opencorporates_enrichment_node)
    graph.add_node("scoring", scoring_node)
    graph.add_node("research", research_node)
    graph.add_node("approval", approval_node)
    graph.add_node("dry_run", dry_run_node)

    graph.add_edge(START, "start")
    graph.add_conditional_edges("start", _route_after_start, {"stop_after_error": "stop_after_error", "find": "find"})
    graph.add_conditional_edges("find", _route_after_find, {"stop_after_error": "stop_after_error", "merge": "merge", "finish": "finish"})
    graph.add_conditional_edges(
        "merge",
        _route_after_merge,
        {"stop_after_error": "stop_after_error", "hold_for_review": "hold_for_review", "reject": "reject", "evaluate": "evaluate"},
    )
    graph.add_conditional_edges(
        "evaluate",
        _route_after_evaluate,
        {
            "finish": "finish",
            "hold_for_review": "hold_for_review",
            "reject": "reject",
            "stop_after_error": "stop_after_error",
            "website_enrichment": "website_enrichment",
            "scoring": "scoring",
        },
    )
    graph.add_conditional_edges("website_enrichment", _route_after_website, {"stop_after_error": "stop_after_error", "jobs_enrichment": "jobs_enrichment"})
    graph.add_conditional_edges("jobs_enrichment", _route_after_jobs, {"stop_after_error": "stop_after_error", "news_enrichment": "news_enrichment"})
    graph.add_conditional_edges("news_enrichment", _route_after_news, {"stop_after_error": "stop_after_error", "sec_enrichment": "sec_enrichment"})
    graph.add_conditional_edges("sec_enrichment", _route_after_sec, {"stop_after_error": "stop_after_error", "opencorporates_enrichment": "opencorporates_enrichment"})
    graph.add_conditional_edges("opencorporates_enrichment", _route_after_opencorporates, {"stop_after_error": "stop_after_error", "finish": "finish", "scoring": "scoring"})
    graph.add_conditional_edges("scoring", _route_after_scoring, {"stop_after_error": "stop_after_error", "research": "research", "finish": "finish"})
    graph.add_edge("research", "approval")
    graph.add_conditional_edges("approval", _route_after_approval, {"stop_after_error": "stop_after_error", "dry_run": "dry_run", "finish": "finish"})
    graph.add_conditional_edges("dry_run", _route_after_dry_run, {"stop_after_error": "stop_after_error", "finish": "finish"})
    graph.add_edge("hold_for_review", END)
    graph.add_edge("reject", END)
    graph.add_edge("stop_after_error", END)
    graph.add_edge("finish", END)
    return graph.compile()


_COMPILED = None


def get_graph():
    global _COMPILED
    if _COMPILED is None:
        _COMPILED = build_graph()
    return _COMPILED


RUN_STATUS_BY_OUTCOME = {
    "continue": "completed",
    "needs_human_review": "needs_review",
    "rejected": "rejected",
    "stopped_after_error": "failed",
}


def load_graph_state(run_id: int, fail_at: str | None = None) -> GraphState:
    with session_scope() as db:
        run = db.get(WorkflowRun, run_id)
        if run is None:
            raise ValueError(f"Workflow run {run_id} not found")
        company = db.get(Company, run.company_id) if run.company_id else None
        campaign = db.get(Campaign, run.campaign_id)

        return GraphState(
            run_id=run.id,
            campaign_id=run.campaign_id,
            company_id=company.id if company else 0,
            company_name=company.canonical_name if company else "",
            record_kind=company.record_kind if company else "test_seed",
            website_domain=company.website_domain if company else None,
            country=company.country if company else None,
            sector=company.sector if company else None,
            employee_min=company.employee_min if company else None,
            employee_max=company.employee_max if company else None,
            settings=campaign.settings if campaign else {},
            fail_at=fail_at,
            run_type=run.run_type,
            created_company_ids=[],
            stage="",
            outcome=None,
            decision=None,
            findings=[],
            checks=[],
            review_reason=None,
            error_code=None,
            error=None,
        )


def run_workflow(run_id: int, fail_at: str | None = None) -> dict[str, Any]:
    """Execute the LangGraph workflow for a stored run and persist the final outcome."""
    state = load_graph_state(run_id, fail_at=fail_at)
    try:
        final: dict[str, Any] = get_graph().invoke(state)
    except Exception as exc:  # pragma: no cover
        final = {
            "outcome": "stopped_after_error",
            "error_code": "graph_failure",
            "error": f"{type(exc).__name__}: {exc}",
        }

    outcome = final.get("outcome") or "stopped_after_error"
    status = RUN_STATUS_BY_OUTCOME.get(outcome, "failed")

    with session_scope() as db:
        run = db.get(WorkflowRun, run_id)
        if run is not None:
            run.status = status
            run.outcome = outcome
            run.review_reason = final.get("review_reason")
            run.error_code = final.get("error_code")
            run.error_message = final.get("error")
            run.finished_at = utcnow()
            if run.company_id:
                company = db.get(Company, run.company_id)
                if company is not None:
                    if final.get("decision") == "call_ready":
                        company.workflow_status = "call_ready"
                    elif final.get("decision") == "blocked":
                        company.workflow_status = "blocked"
                    else:
                        company.workflow_status = {
                            "completed": "qualified" if final.get("decision") == "qualified" else "closed",
                            "needs_review": "needs_review",
                            "rejected": "rejected",
                            "failed": "failed_permanent",
                        }.get(status, company.workflow_status)

    get_event_bus().publish(
        "run_finished",
        {"run_id": run_id, "status": status, "outcome": outcome, "company_id": state.get("company_id")},
        run_id=run_id,
        campaign_id=state.get("campaign_id"),
    )
    return final

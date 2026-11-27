"""Async background Full-Pipeline Campaign Runner with Pause/Resume & Live SSE streaming.

Executes:
  1. LangGraph Discovery Run -> finds real B2B companies via free + configured sources.
  2. Automatic bounded-concurrency per-company LangGraph Qualification Runs
     (Website + DNS/Tech + 5-ATS Jobs + Google News RSS + GLEIF/SEC + 2-Source Fact Verification
      + Deterministic Scoring + Groq AI Research & Multi-Channel Drafts).
  3. Streams real-time cell/row progress to the React workbench via LiveEventBus (SSE).
"""

from __future__ import annotations

import asyncio
import json
from typing import Optional

from .db import session_scope
from .events_bus import get_event_bus
from .graph import emit_event, run_workflow
from .models import Campaign, Company, WorkflowRun, utcnow


async def execute_full_campaign_pipeline(
    parent_run_id: int,
    campaign_id: int,
    max_results: int = 12,
    auto_enrich: bool = True,
    concurrency: int = 2,
) -> None:
    """Background task executing discovery + automatic per-company enrichment/research."""
    bus = get_event_bus()
    started = utcnow()
    emit_event(
        parent_run_id,
        "pipeline_start",
        "ok",
        started,
        campaign_id=campaign_id,
        details={"max_results": max_results, "auto_enrich": auto_enrich},
    )

    # 1. Run Discovery via LangGraph
    discovery_run_id: Optional[int] = None
    with session_scope() as db:
        campaign = db.get(Campaign, campaign_id)
        if not campaign:
            return
        campaign.status = "running"
        orig_settings_json = campaign.settings_json
        temp_settings = campaign.settings.copy()
        temp_settings["max_discovery_results"] = max_results
        campaign.settings_json = json.dumps(temp_settings, ensure_ascii=False)

        d_run = WorkflowRun(
            campaign_id=campaign_id,
            company_id=None,
            run_type="discovery",
            status="running",
            is_test_run=False,
            started_at=utcnow(),
        )
        db.add(d_run)
        db.flush()
        discovery_run_id = d_run.id

    try:
        disc_final = await asyncio.to_thread(run_workflow, discovery_run_id)
    finally:
        with session_scope() as db:
            campaign = db.get(Campaign, campaign_id)
            if campaign:
                campaign.settings_json = orig_settings_json

    created_ids: list[int] = list(disc_final.get("created_company_ids") or [])

    # If discovery merged into already-existing un-enriched companies, pick up those too
    if not created_ids:
        with session_scope() as db:
            pending = (
                db.query(Company)
                .filter(
                    Company.campaign_id == campaign_id,
                    Company.lead_fit_score.is_(None),
                )
                .order_by(Company.id.desc())
                .limit(max_results)
                .all()
            )
            created_ids = [c.id for c in pending]

    with session_scope() as db:
        parent = db.get(WorkflowRun, parent_run_id)
        if parent:
            parent.progress_total = len(created_ids)
            parent.progress_current = 0

    emit_event(
        parent_run_id,
        "discovery_complete",
        "ok" if created_ids else "held_for_review",
        utcnow(),
        campaign_id=campaign_id,
        details={"discovery_run_id": discovery_run_id, "companies_queued": len(created_ids)},
    )

    if not auto_enrich or not created_ids:
        with session_scope() as db:
            parent = db.get(WorkflowRun, parent_run_id)
            if parent:
                parent.status = "completed"
                parent.outcome = "continue"
                parent.finished_at = utcnow()
            campaign = db.get(Campaign, campaign_id)
            if campaign:
                campaign.status = "active"
        bus.publish(
            "pipeline_complete",
            {"run_id": parent_run_id, "campaign_id": campaign_id, "processed": 0},
            run_id=parent_run_id,
            campaign_id=campaign_id,
        )
        return

    # 2. Enrich, Verify, Score, & Research each discovered company via LangGraph
    sem = asyncio.Semaphore(max(1, concurrency))
    completed_count = 0

    async def _process_one(cid: int) -> None:
        nonlocal completed_count
        # Respect Pause toggle cleanly before starting the next company
        while True:
            with session_scope() as db:
                parent = db.get(WorkflowRun, parent_run_id)
                if not parent or parent.status == "cancelled":
                    return
                if not parent.paused:
                    break
            await asyncio.sleep(1.0)

        async with sem:
            comp_name = ""
            with session_scope() as db:
                c = db.get(Company, cid)
                if not c:
                    return
                comp_name = c.canonical_name
                c.workflow_status = "enriching"
                q_run = WorkflowRun(
                    campaign_id=campaign_id,
                    company_id=cid,
                    run_type="qualification",
                    status="running",
                    is_test_run=False,
                    started_at=utcnow(),
                )
                db.add(q_run)
                db.flush()
                q_run_id = q_run.id

            bus.publish(
                "company_enriching",
                {"run_id": parent_run_id, "company_id": cid, "company_name": comp_name, "child_run_id": q_run_id},
                run_id=parent_run_id,
                campaign_id=campaign_id,
            )

            await asyncio.to_thread(run_workflow, q_run_id)
            completed_count += 1

            with session_scope() as db:
                parent = db.get(WorkflowRun, parent_run_id)
                if parent:
                    parent.progress_current = completed_count
                c = db.get(Company, cid)
                score = c.lead_fit_score if c else None
                conf = c.evidence_confidence if c else None
                qstat = c.qualification_status if c else None

            emit_event(
                parent_run_id,
                "company_processed",
                "ok",
                utcnow(),
                campaign_id=campaign_id,
                company_id=cid,
                details={
                    "company_id": cid,
                    "company_name": comp_name,
                    "child_run_id": q_run_id,
                    "lead_fit_score": score,
                    "evidence_confidence": conf,
                    "qualification_status": qstat,
                    "progress": f"{completed_count}/{len(created_ids)}",
                },
            )

    await asyncio.gather(*(_process_one(cid) for cid in created_ids))

    with session_scope() as db:
        parent = db.get(WorkflowRun, parent_run_id)
        if parent and parent.status != "cancelled":
            parent.status = "completed"
            parent.outcome = "continue"
            parent.finished_at = utcnow()
        campaign = db.get(Campaign, campaign_id)
        if campaign:
            campaign.status = "active"

    bus.publish(
        "pipeline_complete",
        {
            "run_id": parent_run_id,
            "campaign_id": campaign_id,
            "processed": completed_count,
            "total": len(created_ids),
        },
        run_id=parent_run_id,
        campaign_id=campaign_id,
    )

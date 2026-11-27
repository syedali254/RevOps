"""Enterprise feature tests: entity hygiene, 2-source verification, DNC, drafts, call notes, audit."""

from __future__ import annotations

import json

from app.connectors.entity_hygiene import (
    extract_ats_from_text_or_url,
    is_valid_company_candidate,
    resolve_timezone,
)
from app.db import SessionLocal
from app.models import Company, Fact, SourceRecord
from app.verification import verify_and_materialize_facts


def test_entity_hygiene_blocks_listicles_and_aggregators():
    ok, _ = is_valid_company_candidate("Top 100 Software Companies in USA", "techreviewer.co", "https://techreviewer.co/top-software")
    assert ok is False

    ok, _ = is_valid_company_candidate("Checking your browser", "f6s.com", "https://f6s.com/companies")
    assert ok is False

    ok, _ = is_valid_company_candidate("Atlanta Cloud Company Profile", "datanyze.com", "https://datanyze.com/companies/atlanta")
    assert ok is False

    ok, _ = is_valid_company_candidate("Linear", "linear.app", "https://linear.app")
    assert ok is True


def test_ats_url_extraction_and_timezone_resolution():
    pairs = extract_ats_from_text_or_url(
        '<a href="https://jobs.ashbyhq.com/linear">Careers</a> '
        '<a href="https://boards.greenhouse.io/stripe/jobs/123">Stripe</a> '
        '<a href="https://jobs.lever.co/netflix">Lever</a>'
    )
    assert ("ashby", "linear") in pairs
    assert ("greenhouse", "stripe") in pairs
    assert ("lever", "netflix") in pairs
    assert resolve_timezone("United States", "San Francisco, CA") == "America/Los_Angeles"
    assert resolve_timezone("United Kingdom", "London") == "Europe/London"


def test_presets_endpoint_returns_one_click_offers(client):
    resp = client.get("/api/presets")
    assert resp.status_code == 200
    presets = resp.json()
    assert len(presets) >= 4
    assert all("id" in p and "settings" in p and "value_proposition" in p["settings"] for p in presets)


def test_two_source_verification_and_conflict_resolution(client, campaign):
    with SessionLocal() as db:
        comp = Company(
            campaign_id=campaign["id"],
            canonical_name="Linear Labs",
            normalized_name="linear labs",
            website_domain="linear-labs.test",
            record_kind="retrieved",
            workflow_status="discovered",
        )
        db.add(comp)
        db.flush()
        cid = comp.id
        db.add(
            SourceRecord(
                company_id=cid,
                source_type="enrichment",
                provider="company_website",
                source_url="https://linear-labs.test/about",
                status="success_with_results",
                raw_payload_json=json.dumps({
                    "fields": [
                        {"field_name": "country", "value": "United States", "snippet": "HQ US"},
                        {"field_name": "employee_min", "value": "30", "snippet": "30 people"},
                    ],
                    "tech_stack": ["Next.js", "HubSpot"],
                }),
            )
        )
        db.add(
            SourceRecord(
                company_id=cid,
                source_type="enrichment",
                provider="yc_oss",
                source_url="https://ycombinator.com/companies/linear-labs",
                status="success_with_results",
                raw_payload_json=json.dumps({
                    "country": "United States",
                    "team_size": 180,
                    "sector": "Developer Tools",
                    "one_liner": "Issue tracking for B2B teams.",
                }),
            )
        )
        db.commit()

    summary = verify_and_materialize_facts(cid)
    assert summary["verified_count"] >= 1
    assert len(summary["conflicts"]) == 1  # 30 vs 180 employees conflicts

    detail = client.get(f"/api/companies/{cid}").json()
    country_fact = next(f for f in detail["facts"] if f["field_name"] == "country")
    assert country_fact["status"] == "verified"
    assert country_fact["independent_source_count"] == 2

    emp_fact = next(f for f in detail["facts"] if f["field_name"] == "employee_count")
    assert emp_fact["status"] == "conflicting"

    # Human resolves the conflict
    resolved = client.post(
        f"/api/facts/{emp_fact['id']}/resolve",
        json={"chosen_value": "180", "reviewer_note": "Confirmed on latest YC profile"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "verified"
    assert resolved.json()["field_value"] == "180"


def test_global_dnc_suppression_blocks_approval_and_call_opt_out(client, campaign):
    run = client.post(
        "/api/runs",
        json={
            "campaign_id": campaign["id"],
            "company": {
                "canonical_name": "Blocked Corp",
                "website_domain": "blockedcorp.example.com",
                "country": "United States",
                "sector": "software",
                "employee_min": 40,
                "employee_max": 90,
            },
        },
    ).json()
    cid = run["company_id"]

    # Add call note with do_not_contact -> automatically suppresses domain globally
    note_resp = client.post(
        f"/api/companies/{cid}/call-notes",
        json={"outcome": "do_not_contact", "notes": "Prospect asked not to be contacted."},
    )
    assert note_resp.status_code == 201

    dnc_list = client.get("/api/suppression").json()
    assert any(e["normalized_value"] == "blockedcorp.example.com" for e in dnc_list)

    # Approval must now be rejected with 409
    approve_resp = client.post(f"/api/companies/{cid}/approve")
    assert approve_resp.status_code == 409

    # CRM outbox queued the event
    outbox = client.get("/api/crm/outbox").json()
    assert any(item["company_id"] == cid for item in outbox)


def test_draft_edit_approval_and_accuracy_audit(client, campaign):
    run = client.post(
        "/api/runs",
        json={
            "campaign_id": campaign["id"],
            "company": {
                "canonical_name": "Ready SaaS Inc",
                "website_domain": "readysaas.example.com",
                "country": "United States",
                "sector": "software",
                "employee_min": 50,
                "employee_max": 120,
            },
        },
    ).json()
    cid = run["company_id"]
    detail = client.get(f"/api/companies/{cid}").json()
    assert len(detail["drafts"]) >= 3

    email_draft = next(d for d in detail["drafts"] if d["channel"] == "email")
    edited = client.put(
        f"/api/drafts/{email_draft['id']}",
        json={"subject": "Updated subject", "body": "Hi Ready SaaS team — custom edited body for review."},
    )
    assert edited.status_code == 200
    assert edited.json()["version"] == email_draft["version"] + 1
    assert edited.json()["status"] == "draft"

    approved = client.post(f"/api/companies/{cid}/approve")
    assert approved.status_code == 200
    assert approved.json()["workflow_status"] == "call_ready"

    # CSV export works
    csv_resp = client.get(f"/api/campaigns/{campaign['id']}/export-csv")
    assert csv_resp.status_code == 200
    assert "Ready SaaS Inc" in csv_resp.text

    # Audit endpoint works
    audit = client.get("/api/audit/facts").json()
    assert audit["target_accuracy_pct"] == 90.0
    if audit["items"]:
        fid = audit["items"][0]["fact_id"]
        v = client.post(f"/api/audit/facts/{fid}", json={"verdict": "correct", "reviewer_note": "Verified"})
        assert v.status_code == 200
        audit2 = client.get("/api/audit/facts").json()
        assert audit2["measured_accuracy_pct"] == 100.0

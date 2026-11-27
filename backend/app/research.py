"""Evidence-backed Research Dossier & Multi-Channel Outreach Draft Engine.

Generates:
1. Structured `ResearchProfile` JSON + clean Markdown research brief (Groq AI when
   configured, with strict DB evidence-ID validation and zero-downtime deterministic fallback).
2. Versioned multi-channel `OutreachDraft` rows (`email`, `linkedin`, `phone`, `website_form`)
   stored in SQLite `outreach_drafts` with clickable evidence references and honest
   company-level fallback when no personal decision maker is evidenced.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field

from .ai.groq_client import get_groq_service
from .db import session_scope
from .models import Campaign, Company, Fact, OutreachDraft, OutreachEvent, Person, SourceRecord


# Compact, strictly validated schemas sized to stay well under Groq's 8,000 TPM free limit
class _HypothesisItem(BaseModel):
    hypothesis: str
    evidence_ids: list[int] = Field(default_factory=list)
    confidence: str = "medium"


class _BriefAIOutput(BaseModel):
    company_summary: str
    who_they_sell_to: str = "Unknown from current sources"
    why_now_trigger: str
    pain_point_hypotheses: list[_HypothesisItem] = Field(default_factory=list)
    connection_points: list[str] = Field(default_factory=list)
    opening_line: str
    suggested_questions: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    evidence_ids: list[int] = Field(default_factory=list)
    fallback_used: bool = False


class _ChannelDraftItem(BaseModel):
    channel: str  # email | linkedin | phone | website_form
    subject: Optional[str] = None
    body: str
    evidence_ids: list[int] = Field(default_factory=list)
    fallback_used: bool = False


class _MultiChannelDraftAIOutput(BaseModel):
    drafts: list[_ChannelDraftItem] = Field(default_factory=list)


def _collect_evidence(company: Company) -> dict[str, Any]:
    """Collect SourceRecords, Facts, and People from SQLite for a company."""
    with session_scope() as db:
        sources = (
            db.query(SourceRecord)
            .filter(SourceRecord.company_id == company.id)
            .order_by(SourceRecord.retrieved_at.desc())
            .all()
        )
        facts = db.query(Fact).filter(Fact.company_id == company.id).all()
        people = db.query(Person).filter(Person.company_id == company.id).all()

    records: list[dict[str, Any]] = []
    by_provider: dict[str, list[dict[str, Any]]] = {}
    for src in sources:
        try:
            payload = json.loads(src.raw_payload_json) if src.raw_payload_json else {}
        except Exception:
            payload = {}
        item = {
            "id": src.id,
            "provider": src.provider,
            "source_type": src.source_type,
            "source_url": src.source_url,
            "retrieved_at": src.retrieved_at.isoformat() if src.retrieved_at else None,
            "published_at": src.published_at.isoformat() if src.published_at else None,
            "status": src.status,
            "error_message": src.error_message,
            "raw_payload": payload,
        }
        records.append(item)
        by_provider.setdefault(src.provider, []).append(item)

    fact_list = [
        {
            "id": f.id,
            "field_name": f.field_name,
            "value": f.field_value,
            "status": f.status,
            "confidence": f.confidence,
            "independent_sources": f.independent_source_count,
        }
        for f in facts
    ]
    people_list = [
        {
            "id": p.id,
            "full_name": p.full_name,
            "title_as_found": p.title_as_found,
            "work_email": p.work_email,
            "email_status": p.email_status,
            "phone": p.phone,
            "source_url": p.source_url,
        }
        for p in people
    ]
    return {
        "records": records,
        "valid_ids": {r["id"] for r in records if r["status"] == "success_with_results"},
        "by_provider": by_provider,
        "facts": fact_list,
        "people": people_list,
    }


def _compact_evidence_context(company: Company, evidence: dict[str, Any], campaign: Optional[Campaign]) -> str:
    """Build a crisp, token-budgeted (<1,400 tokens) evidence pack for Groq."""
    lines = [
        f"COMPANY: {company.canonical_name} | Domain: {company.website_domain or 'Unknown'} | "
        f"Country: {company.country or 'Unknown'} | HQ: {company.hq_city or 'Unknown'} | "
        f"Sector: {company.sector or 'Unknown'} | Employees: {company.employee_min or 'Unknown'}-{company.employee_max or 'Unknown'}",
        f"TECH STACK: {', '.join(company.tech_stack[:12]) or 'Unknown'} | Email Suite: {company.email_provider or 'Unknown'} | Phone: {company.phone_system or 'Unknown'} | ATS: {company.ats_platform or 'Unknown'} ({company.open_roles_count} open roles)",
    ]
    if campaign:
        s = campaign.settings or {}
        if s.get("value_proposition"):
            lines.append(f"OUR OFFER / VALUE PROP: {s['value_proposition']}")
        if s.get("campaign_goal"):
            lines.append(f"CAMPAIGN GOAL: {s['campaign_goal']}")
        if s.get("target_titles"):
            lines.append(f"TARGET BUYERS: {', '.join(s['target_titles'][:5])}")

    if evidence["people"]:
        lines.append("PUBLICLY EVIDENCED PEOPLE:")
        for p in evidence["people"][:4]:
            lines.append(f"  - {p['full_name']} ({p['title_as_found'] or 'Title unknown'}) [source: {p['source_url'] or 'website'}]")
    else:
        lines.append("PUBLICLY EVIDENCED PEOPLE: None found (MUST use company-level fallback, fallback_used=true)")

    lines.append("RETRIEVED EVIDENCE RECORDS (cite ONLY these exact integer IDs):")
    for rec in evidence["records"]:
        if rec["status"] != "success_with_results":
            continue
        p = rec["raw_payload"]
        summary_bits: list[str] = []
        if isinstance(p, dict):
            for k in ("snippet", "one_liner", "homepage_excerpt", "sample_job", "legal_name", "dmarc_policy", "email_provider"):
                if p.get(k):
                    summary_bits.append(f"{k}={str(p[k])[:180]}")
            if p.get("positions"):
                summary_bits.append(f"open_roles={p['positions'][:6]}")
            if p.get("department_breakdown"):
                summary_bits.append(f"depts={p['department_breakdown']}")
            if p.get("articles"):
                titles = [a.get("title", "")[:100] for a in p["articles"][:3]]
                summary_bits.append(f"news={titles}")
            if p.get("fields"):
                fvals = [f"{f.get('field_name')}:{str(f.get('value'))[:80]}" for f in p["fields"][:4]]
                summary_bits.append("fields=" + "; ".join(fvals))
        summary = " | ".join(summary_bits) or "retrieved"
        lines.append(f"  [ID={rec['id']}] {rec['provider']} ({rec['source_url'] or 'n/a'}): {summary[:380]}")

    return "\n".join(lines)[:5200]


def _validate_ids(ids: list[int], valid_ids: set[int]) -> list[int]:
    return [i for i in ids if i in valid_ids]


def _profile_to_markdown(profile: dict[str, Any], company: Company, campaign: Optional[Campaign]) -> str:
    """Render a structured ResearchProfile dict into clean, readable caller markdown."""
    lines = [
        f"# Account Intelligence Brief: {company.canonical_name}",
        f"**Campaign:** {campaign.name if campaign else 'N/A'}  |  "
        f"**Model:** {profile.get('model_version', 'deterministic-template')}  |  "
        f"**Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "## Executive Overview",
        profile.get("company_summary") or f"{company.canonical_name} operates in {company.sector or 'B2B technology'}.",
        "",
        f"**Target Customers:** {profile.get('who_they_sell_to') or 'Unknown from retrieved sources'}",
        f"**Why Now Trigger:** {profile.get('why_now_trigger') or 'ICP alignment based on retrieved profile'}",
        "",
    ]

    pains = profile.get("pain_point_hypotheses") or []
    if pains:
        lines.append("## Evidence-Backed Pain Hypotheses")
        for item in pains:
            cites = ", ".join(f"[Source #{i}]" for i in item.get("evidence_ids", []))
            lines.append(f"- **Hypothesis ({item.get('confidence', 'medium')}):** {item.get('hypothesis')} {cites}".strip())
        lines.append("")

    conns = profile.get("connection_points") or []
    if conns:
        lines.append("## Connection Points")
        for c in conns:
            lines.append(f"- {c}")
        lines.append("")

    if profile.get("opening_line"):
        lines.append("## Recommended Opening Line")
        lines.append(f"> {profile['opening_line']}")
        lines.append("")

    qs = profile.get("suggested_questions") or []
    if qs:
        lines.append("## Suggested Discovery Questions")
        for idx, q in enumerate(qs[:3], 1):
            lines.append(f"{idx}. {q}")
        lines.append("")

    unknowns = profile.get("unknowns") or []
    if unknowns:
        lines.append("## Unknowns & Verification Gaps")
        for u in unknowns:
            lines.append(f"- {u}")
        lines.append("")

    return "\n".join(lines).strip()


def _deterministic_profile_and_drafts(
    company: Company, evidence: dict[str, Any], campaign: Optional[Campaign]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Build a crisp, trigger-anchored research profile & channel drafts without LLM."""
    valid_ids = sorted(evidence["valid_ids"])
    top_ids = valid_ids[:3]
    settings = campaign.settings if campaign else {}
    value_prop = settings.get("value_proposition") or "helping B2B tech teams accelerate pipeline and operational efficiency"
    goal = settings.get("campaign_goal") or "a quick 15-minute discovery call"

    named_people = [p for p in evidence["people"] if "public contact" not in p["full_name"].lower()]
    primary_person = named_people[0] if named_people else None
    fallback_used = primary_person is None

    # Find strongest observed trigger (hiring > news > tech > general)
    hiring_text = None
    news_text = None
    for rec in evidence["records"]:
        if rec["status"] != "success_with_results":
            continue
        p = rec["raw_payload"]
        if rec["provider"] in ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "remoteok", "remotive", "hn") and not hiring_text:
            jc = p.get("job_count") or (p.get("provider_meta") or {}).get("job_count") or company.open_roles_count
            sample = p.get("sample_job") or (p.get("positions") or [""])[0]
            if sample:
                hiring_text = f"currently hiring for {sample}" + (f" ({jc} open roles)" if jc and jc > 1 else "")
        if rec["provider"] in ("google_news_rss", "gnews") and not news_text:
            arts = p.get("articles") or []
            if arts:
                news_text = f"recent press: \"{arts[0].get('title', '')[:90]}\""

    tech_summary = ", ".join(company.tech_stack[:4]) if company.tech_stack else None

    if hiring_text:
        why_now = f"{company.canonical_name} is {hiring_text}, signaling active budget and scaling demand."
        trigger_hook = f"saw {company.canonical_name} is {hiring_text}"
    elif news_text:
        why_now = f"{company.canonical_name} appeared in {news_text}."
        trigger_hook = f"caught the {news_text}"
    elif tech_summary:
        why_now = f"Verified active stack ({tech_summary}) aligned with campaign target profile."
        trigger_hook = f"noticed {company.canonical_name} runs {tech_summary} while scaling in {company.sector or 'B2B tech'}"
    else:
        why_now = f"Matches target criteria ({company.sector or 'B2B technology'}, {company.country or 'target region'})."
        trigger_hook = f"reviewed {company.canonical_name}'s public focus in {company.sector or 'B2B software'}"

    greeting = f"Hi {primary_person['full_name'].split()[0]}," if primary_person else f"Hi {company.canonical_name} team,"
    opening_line = f"{greeting} I {trigger_hook} — curious how your team is prioritizing {goal.lower()} right now?"

    unknowns = []
    if not named_people:
        unknowns.append("No named decision maker publicly verified on website or filings (company-level opening used).")
    if not company.employee_min:
        unknowns.append("Exact employee headcount not independently corroborated.")
    if not hiring_text:
        unknowns.append("No open public ATS roles detected.")
    if not news_text:
        unknowns.append("No recent disambiguated press or funding coverage found.")

    pains = [
        {
            "hypothesis": f"Scaling execution while {hiring_text}" if hiring_text else f"Operational growth bottlenecks in {company.sector or 'B2B tech'}",
            "evidence_ids": top_ids[:2],
            "confidence": "medium" if hiring_text else "low",
        }
    ]
    if company.email_provider and any(f["field_name"] == "dmarc_policy" and f["value"] in ("missing", "none") for f in evidence["facts"]):
        pains.append({
            "hypothesis": "DMARC policy is not enforced (missing/none), which can hurt enterprise security reviews and deliverability.",
            "evidence_ids": top_ids[:1],
            "confidence": "high",
        })

    questions = [
        f"With {company.canonical_name} {hiring_text or 'growing in ' + (company.sector or 'your market')}, where is the team hitting the biggest bottleneck this quarter?",
        f"How are you evaluating outside partners vs. internal hiring when it comes to {value_prop[:95]}?",
    ]

    conn_points = []
    if company.hq_city:
        conn_points.append(f"HQ / Location: {company.hq_city}")
    if tech_summary:
        conn_points.append(f"Observed stack: {tech_summary}")
    if hiring_text:
        conn_points.append(f"Hiring signal: {hiring_text}")
    if news_text:
        conn_points.append(f"Press signal: {news_text}")

    profile = {
        "company_summary": company.description or f"{company.canonical_name} is a {company.sector or 'B2B technology'} company based in {company.hq_city or company.country or 'an unverified location'}.",
        "who_they_sell_to": "B2B technology / enterprise buyers (inferred from public profile)",
        "why_now_trigger": why_now,
        "pain_point_hypotheses": pains,
        "connection_points": conn_points,
        "opening_line": opening_line,
        "suggested_questions": questions,
        "unknowns": unknowns,
        "evidence_ids": top_ids,
        "fallback_used": fallback_used,
        "model_version": "deterministic-evidence-v2",
    }

    drafts = [
        {
            "channel": "email",
            "subject": f"Quick question re: {company.canonical_name}"[:50],
            "body": (
                f"{greeting}\n\n"
                f"I {trigger_hook}. {value_prop}\n\n"
                f"{questions[0]}\n\n"
                f"Open to {goal} next week?\n\n"
                "---\nIf this isn't relevant right now, reply 'opt out' and we will immediately suppress your address across all channels."
            ),
            "evidence_ids": top_ids,
            "fallback_used": fallback_used,
            "suggested_questions": questions,
        },
        {
            "channel": "linkedin",
            "subject": None,
            "body": f"{greeting} {trigger_hook} — impressed by what {company.canonical_name} is building. Would love to connect and share a quick benchmark relevant to your team."[:295],
            "evidence_ids": top_ids,
            "fallback_used": fallback_used,
            "suggested_questions": [],
        },
        {
            "channel": "phone",
            "subject": "Pre-call opener & discovery prompts",
            "body": opening_line,
            "evidence_ids": top_ids,
            "fallback_used": fallback_used,
            "suggested_questions": questions,
        },
        {
            "channel": "website_form",
            "subject": f"Inquiry for {company.canonical_name}",
            "body": f"Hello {company.canonical_name} team — I {trigger_hook}. {value_prop} Happy to share a brief breakdown if helpful; no follow-ups if not a fit.",
            "evidence_ids": top_ids,
            "fallback_used": True,
            "suggested_questions": [],
        },
    ]
    return profile, drafts


async def _generate_groq_research_and_drafts(
    company: Company, evidence: dict[str, Any], campaign: Optional[Campaign]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Call Groq multi-model router with strict citation validation."""
    groq = get_groq_service()
    context = _compact_evidence_context(company, evidence, campaign)
    valid_ids = evidence["valid_ids"]
    named_people = [p for p in evidence["people"] if "public contact" not in p["full_name"].lower()]

    brief_messages = [
        {
            "role": "system",
            "content": (
                "You are an enterprise B2B sales intelligence analyst. Build a concise, "
                "evidence-grounded account brief using ONLY the provided evidence records. "
                "NEVER invent people, numbers, funding, tools, or URLs. "
                "Cite ONLY integer IDs from the RETRIEVED EVIDENCE RECORDS list. "
                "Label pain points as hypotheses. If no named decision maker is listed, "
                "set fallback_used=true and write a company-level opening anchored to a real signal."
            ),
        },
        {"role": "user", "content": context},
    ]

    ai_brief, brief_resp = await groq.structured_completion(
        brief_messages,
        _BriefAIOutput,
        tier="reasoning",
        operation="research_brief",
        company_id=company.id,
        temperature=0.15,
        max_tokens=1400,
    )

    # Enforce citation integrity deterministically in Python
    profile = {
        "company_summary": ai_brief.company_summary,
        "who_they_sell_to": ai_brief.who_they_sell_to,
        "why_now_trigger": ai_brief.why_now_trigger,
        "pain_point_hypotheses": [
            {
                "hypothesis": h.hypothesis,
                "evidence_ids": _validate_ids(h.evidence_ids, valid_ids),
                "confidence": h.confidence,
            }
            for h in ai_brief.pain_point_hypotheses[:4]
        ],
        "connection_points": ai_brief.connection_points[:5],
        "opening_line": ai_brief.opening_line,
        "suggested_questions": ai_brief.suggested_questions[:3],
        "unknowns": ai_brief.unknowns[:6],
        "evidence_ids": _validate_ids(ai_brief.evidence_ids, valid_ids),
        "fallback_used": True if not named_people else ai_brief.fallback_used,
        "model_version": brief_resp.model,
    }

    # Generate multi-channel drafts grounded in the validated research profile
    settings = campaign.settings if campaign else {}
    value_prop = settings.get("value_proposition") or "Help scaling B2B tech companies accelerate GTM and engineering velocity."
    goal = settings.get("campaign_goal") or "Book a 15-minute discovery call"
    recipient = f"{named_people[0]['full_name']} ({named_people[0]['title_as_found']})" if named_people else "Company team (no named decision maker — use company-level opening)"

    draft_messages = [
        {
            "role": "system",
            "content": (
                "You are an elite B2B copywriter. Write 4 crisp, human, signal-anchored drafts "
                "(channels: 'email', 'linkedin', 'phone', 'website_form') grounded ONLY in the "
                "provided research profile. Rules: Email subject <50 chars, body 80-140 words with "
                "clear opt-out footer; LinkedIn connection note <290 chars (human-operated, zero spam); "
                "Phone is a 2-sentence natural opener; NEVER invent facts or names."
            ),
        },
        {
            "role": "user",
            "content": (
                f"COMPANY: {company.canonical_name}\n"
                f"RECIPIENT: {recipient}\n"
                f"VALUE PROP: {value_prop}\n"
                f"GOAL: {goal}\n"
                f"VALID EVIDENCE IDS: {sorted(valid_ids)}\n"
                f"RESEARCH PROFILE: {json.dumps(profile, ensure_ascii=False)[:2200]}"
            ),
        },
    ]

    ai_drafts, draft_resp = await groq.structured_completion(
        draft_messages,
        _MultiChannelDraftAIOutput,
        tier="reasoning",
        operation="outreach_drafts",
        company_id=company.id,
        temperature=0.25,
        max_tokens=1600,
    )

    drafts_out: list[dict[str, Any]] = []
    for d in ai_drafts.drafts:
        ch = d.channel.strip().lower()
        if ch not in ("email", "linkedin", "phone", "website_form"):
            continue
        body = d.body.strip()
        if ch == "email" and "opt" not in body.lower() and "unsubscribe" not in body.lower():
            body += "\n\n---\nIf this isn't relevant, reply 'opt out' and we will suppress your contact across all channels."
        drafts_out.append({
            "channel": ch,
            "subject": d.subject[:200] if d.subject else (f"Quick question for {company.canonical_name}" if ch == "email" else None),
            "body": body,
            "evidence_ids": _validate_ids(d.evidence_ids, valid_ids) or profile["evidence_ids"][:2],
            "fallback_used": True if not named_people else d.fallback_used,
            "suggested_questions": profile["suggested_questions"] if ch in ("phone", "email") else [],
            "model_name": draft_resp.model,
        })

    if not drafts_out:
        _, fallback_drafts = _deterministic_profile_and_drafts(company, evidence, campaign)
        drafts_out = fallback_drafts

    return profile, drafts_out


def generate_and_persist_research_and_drafts(
    company_id: int,
    campaign_id: Optional[int] = None,
) -> dict[str, Any]:
    """Generate research brief + structured profile + multi-channel drafts and save to SQLite."""
    with session_scope() as db:
        company = db.get(Company, company_id)
        if company is None:
            raise ValueError(f"Company {company_id} not found")
        campaign = db.get(Campaign, campaign_id or company.campaign_id)

    evidence = _collect_evidence(company)
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    used_ai = False
    ai_error: Optional[str] = None

    if groq_key and evidence["valid_ids"]:
        try:
            profile, drafts = asyncio.run(_generate_groq_research_and_drafts(company, evidence, campaign))
            used_ai = True
        except Exception as exc:
            ai_error = f"{type(exc).__name__}: {exc}"
            profile, drafts = _deterministic_profile_and_drafts(company, evidence, campaign)
    else:
        profile, drafts = _deterministic_profile_and_drafts(company, evidence, campaign)

    markdown = _profile_to_markdown(profile, company, campaign)
    model_used = str(profile.get("model_version") or "deterministic-evidence-v2")

    with session_scope() as db:
        c = db.get(Company, company_id)
        if c:
            c.research_brief = markdown
            c.research_profile_json = json.dumps(profile, ensure_ascii=False)
            c.research_generated_at = datetime.now(timezone.utc)
            c.research_model_version = model_used[:80]

            primary_person = (
                db.query(Person)
                .filter(Person.company_id == company_id)
                .order_by(Person.id.asc())
                .first()
            )
            existing_drafts = {
                d.channel: d
                for d in db.query(OutreachDraft).filter(OutreachDraft.company_id == company_id).all()
            }
            for d_item in drafts:
                ch = d_item["channel"]
                ev_json = json.dumps(d_item.get("evidence_ids", []))
                sq_json = json.dumps(d_item.get("suggested_questions", []))
                existing = existing_drafts.get(ch)
                # Preserve human-approved drafts unless regenerated explicitly
                if existing is not None and existing.status == "approved":
                    continue
                if existing is not None:
                    existing.subject = d_item.get("subject")
                    existing.body = d_item["body"]
                    existing.evidence_ids_json = ev_json
                    existing.suggested_questions_json = sq_json
                    existing.fallback_used = bool(d_item.get("fallback_used", True))
                    existing.personalization_type = "company_level" if existing.fallback_used else "personal"
                    existing.version += 1
                    existing.model_name = d_item.get("model_name") or model_used
                else:
                    db.add(
                        OutreachDraft(
                            company_id=company_id,
                            person_id=primary_person.id if primary_person else None,
                            channel=ch,
                            subject=d_item.get("subject"),
                            body=d_item["body"],
                            evidence_ids_json=ev_json,
                            suggested_questions_json=sq_json,
                            fallback_used=bool(d_item.get("fallback_used", True)),
                            personalization_type="company_level" if d_item.get("fallback_used", True) else "personal",
                            status="draft",
                            model_name=d_item.get("model_name") or model_used,
                        )
                    )
            db.add(
                OutreachEvent(
                    company_id=company_id,
                    person_id=primary_person.id if primary_person else None,
                    channel="all",
                    event_type="draft_created",
                    is_manual=False,
                    is_dry_run=True,
                    metadata_json=json.dumps({
                        "channels": [d["channel"] for d in drafts],
                        "used_ai": used_ai,
                        "model": model_used,
                        "ai_fallback_reason": ai_error,
                    }),
                )
            )

    return {
        "markdown": markdown,
        "profile": profile,
        "drafts_count": len(drafts),
        "used_ai": used_ai,
        "model": model_used,
        "ai_error": ai_error,
    }


def generate_research_brief(
    company: Company,
    campaign: Optional[Campaign] = None,
    ai_model: Optional[str] = None,
) -> str:
    """Backwards-compatible entry point returning the generated markdown brief."""
    result = generate_and_persist_research_and_drafts(
        company.id,
        campaign.id if campaign else company.campaign_id,
    )
    return result["markdown"]


def generate_research_brief_for_company(
    company_id: int,
    campaign_id: Optional[int] = None,
) -> str:
    result = generate_and_persist_research_and_drafts(company_id, campaign_id)
    return result["markdown"]

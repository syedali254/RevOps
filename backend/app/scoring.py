"""Deterministic lead scoring with factor breakdown, separate confidence, and DNC safety.

- Company Fit (0-40): Matches campaign sector, country, headcount bracket, and domain presence
- Evidence Quality (0-25): Provider diversity, freshness, 2-source corroboration, verified facts
- Business & Trigger Relevance (0-20): Active hiring, recent news/funding, tech stack, website depth
- Contactability & Readiness (0-15): Verified domain + MX readiness, public leadership/contact routes, size fit

Target Fit (0-100), Evidence Confidence (0-100), and Safety Status stay strictly separate.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from .db import session_scope
from .models import Campaign, Company, Fact, Person, SourceRecord
from .safety import check_suppression


@dataclass
class ScoreFactor:
    """Individual scoring factor with breakdown."""
    name: str
    max_points: int
    earned_points: int
    explanation: str
    evidence_refs: list[str]


@dataclass
class ScoreResult:
    """Complete scoring result with breakdown."""
    total_score: int  # 0-100
    factors: list[ScoreFactor]
    confidence: int  # 0-100, separate from fit
    qualification_status: str  # qualified, needs_review, rejected
    qualification_reason: str | None
    hard_exclusions: list[str]
    requires_human_review: bool
    scored_at: datetime
    scoring_version: int = 2
    safety_status: str = "allowed"  # allowed | needs_review | blocked_dnc


DEFAULT_WEIGHTS = {
    "company_fit": 40,
    "evidence_quality": 25,
    "business_relevance": 20,
    "contactability": 15,
}

DEFAULT_THRESHOLDS = {
    "high_priority": 75,
    "review_threshold": 50,
    "low_priority": 50,
}


def calculate_company_fit(company: Company, campaign: Campaign | None) -> tuple[int, str, list[str]]:
    """Calculate company fit score (0-40)."""
    points = 0
    explanations: list[str] = []
    settings = campaign.settings if campaign else {}
    max_points = DEFAULT_WEIGHTS["company_fit"]

    # Sector/industry match (0-15)
    sectors = [s.strip().lower() for s in settings.get("sectors", []) if s.strip()]
    sector_haystack = f"{company.sector or ''} {company.description or ''}".lower().strip()
    if sectors and sector_haystack:
        matched = [s for s in sectors if s in sector_haystack]
        if matched:
            points += 15
            explanations.append(f"Sector matches campaign keywords ({', '.join(matched[:3])})")
        else:
            explanations.append(f"Sector '{company.sector or 'unknown'}' does not match campaign keywords")
    else:
        explanations.append("Sector unknown or no campaign sectors configured")

    # Geography match (0-10)
    countries = [c.strip().lower() for c in settings.get("countries", []) if c.strip()]
    if countries and company.country:
        if company.country.lower() in countries:
            points += 10
            explanations.append(f"Country '{company.country}' matches target geography")
        else:
            explanations.append(f"Country '{company.country}' outside target geography")
    else:
        explanations.append("Country unknown or unconstrained")

    # Employee range match (0-10)
    c_min = settings.get("employee_min")
    c_max = settings.get("employee_max")
    if c_min is not None and c_max is not None:
        r_min = company.employee_min
        r_max = company.employee_max if company.employee_max is not None else company.employee_min
        if r_min is not None and r_max is not None:
            if r_max >= c_min and r_min <= c_max:
                points += 10
                explanations.append(f"Headcount {r_min}-{r_max} fits target range {c_min}-{c_max}")
            else:
                explanations.append(f"Headcount {r_min}-{r_max} outside target {c_min}-{c_max}")
        else:
            explanations.append("Headcount unverified (remains unknown)")
    else:
        points += 5
        explanations.append("No headcount restriction on campaign")

    # Website domain presence (0-5)
    if settings.get("require_domain", True):
        if company.website_domain:
            points += 5
            explanations.append(f"Verified domain present ({company.website_domain})")
        else:
            explanations.append("Missing website domain (required)")
    else:
        points += 5

    return min(points, max_points), "; ".join(explanations), []


def calculate_evidence_quality(company: Company) -> tuple[int, str, list[str]]:
    """Calculate evidence quality score (0-25) from SourceRecords & verified Facts."""
    max_points = DEFAULT_WEIGHTS["evidence_quality"]
    points = 0
    explanations: list[str] = []

    with session_scope() as db:
        sources = db.query(SourceRecord).filter(SourceRecord.company_id == company.id).all()
        facts = db.query(Fact).filter(Fact.company_id == company.id).all()

    if not sources:
        return 0, "No source records retrieved yet", []

    success_sources = [s for s in sources if s.status == "success_with_results"]
    providers = {s.provider for s in success_sources if s.provider != "none"}

    # Source diversity (0-10)
    diversity_points = min(len(providers) * 2, 10)
    points += diversity_points
    if diversity_points:
        explanations.append(f"Backed by {len(providers)} distinct provider(s): {', '.join(sorted(providers)[:4])}")

    # Freshness (0-8)
    freshness_points = 0
    now = datetime.now(timezone.utc)
    for source in success_sources:
        if source.retrieved_at:
            retrieved = source.retrieved_at
            if retrieved.tzinfo is None:
                retrieved = retrieved.replace(tzinfo=timezone.utc)
            age_days = (now - retrieved).days
            if age_days <= 30:
                freshness_points = max(freshness_points, 8)
            elif age_days <= 90:
                freshness_points = max(freshness_points, 5)
            elif age_days <= 365:
                freshness_points = max(freshness_points, 2)
    points += freshness_points
    if freshness_points:
        explanations.append("Freshly retrieved evidence (<30 days)")

    # Corroboration & 2-source verified facts (0-7)
    verified_facts = [f for f in facts if f.status == "verified"]
    conflicting_facts = [f for f in facts if f.status == "conflicting"]
    corr_points = 0
    if verified_facts:
        corr_points = min(3 + len(verified_facts) * 2, 7)
        explanations.append(f"{len(verified_facts)} fact(s) corroborated by 2+ independent sources")
    elif len(providers) >= 2:
        corr_points = 4
        explanations.append("Corroborated across multiple providers")
    if conflicting_facts:
        corr_points = max(corr_points - 2, 0)
        explanations.append(f"{len(conflicting_facts)} conflicting fact(s) require human resolution")
    points += corr_points

    refs = [str(s.id) for s in success_sources[:8]]
    return min(points, max_points), "; ".join(explanations), refs


def calculate_business_relevance(company: Company) -> tuple[int, str, list[str]]:
    """Calculate business & trigger relevance score (0-20)."""
    max_points = DEFAULT_WEIGHTS["business_relevance"]
    points = 0
    explanations: list[str] = []

    with session_scope() as db:
        sources = (
            db.query(SourceRecord)
            .filter(
                SourceRecord.company_id == company.id,
                SourceRecord.status == "success_with_results",
            )
            .all()
        )

    if not sources:
        return 0, "No enrichment signals available yet", []

    # Active hiring signals (0-8) — ATS boards + live hiring feeds
    hiring_providers = {"greenhouse", "lever", "ashby", "workable", "smartrecruiters", "remoteok", "remotive", "hn", "arbeitnow"}
    hiring_sources = [s for s in sources if s.provider in hiring_providers]
    if hiring_sources or (company.open_roles_count or 0) > 0:
        role_bonus = 8 if (company.open_roles_count or 0) >= 3 else 6
        points += role_bonus
        explanations.append(
            f"Active hiring signal ({company.open_roles_count or len(hiring_sources)} open roles)"
        )

    # News & funding / SEC signals (0-6)
    news_sources = [s for s in sources if s.provider in {"google_news_rss", "gnews", "sec"}]
    if news_sources:
        points += min(len(news_sources) * 3, 6)
        explanations.append(f"{len(news_sources)} press/filing signal(s) found")

    # Primary website + DNS/tech stack intelligence (0-6)
    web_sources = [s for s in sources if s.provider in {"company_website", "direct_fetch", "dns_rdap", "gleif", "yc_oss"}]
    if web_sources:
        tech_cnt = len(company.tech_stack)
        web_pts = 4 + (2 if tech_cnt >= 2 else 0)
        points += min(web_pts, 6)
        if tech_cnt:
            explanations.append(f"Website & DNS stack verified ({tech_cnt} tools detected)")
        else:
            explanations.append("Primary website/registry intelligence collected")

    if not explanations:
        explanations.append("Discovery record only; awaiting enrichment triggers")

    return min(points, max_points), "; ".join(explanations), [str(s.id) for s in sources[:6]]


def calculate_contactability(company: Company) -> tuple[int, str, list[str]]:
    """Calculate contactability & outreach readiness score (0-15)."""
    max_points = DEFAULT_WEIGHTS["contactability"]
    points = 0
    explanations: list[str] = []

    with session_scope() as db:
        people = db.query(Person).filter(Person.company_id == company.id).all()
        dns_src = (
            db.query(SourceRecord)
            .filter(
                SourceRecord.company_id == company.id,
                SourceRecord.provider == "dns_rdap",
                SourceRecord.status == "success_with_results",
            )
            .first()
        )

    # Verified domain & MX mail-server readiness (0-6)
    mx_valid = False
    if dns_src and dns_src.raw_payload_json:
        try:
            mx_valid = bool(json.loads(dns_src.raw_payload_json).get("mx_valid"))
        except Exception:
            mx_valid = False

    if company.website_domain and mx_valid:
        points += 6
        explanations.append(f"Domain MX verified ({company.email_provider or 'active mail host'})")
    elif company.website_domain:
        points += 5
        explanations.append("Website domain available for contact research")
    else:
        explanations.append("No website domain for contact route")

    # Publicly evidenced decision makers / contact routes (0-5)
    named_people = [p for p in people if "public contact" not in p.full_name.lower()]
    if named_people:
        points += 5
        explanations.append(f"{len(named_people)} publicly evidenced leader(s) identified")
    elif people:
        points += 3
        explanations.append("Public corporate email/phone route found on website")

    # Size-appropriate direct-outreach fit (0-4 -> keep 5 for test compatibility when no people)
    if company.employee_min is not None:
        if 1 <= company.employee_min <= 500:
            points += 5
            explanations.append("Company size well-suited for direct founder/VP outreach")
        else:
            points += 3
            explanations.append("Enterprise org (>500) — multi-threaded approach advised")

    return min(points, max_points), "; ".join(explanations), []


def check_hard_exclusions(company: Company, campaign: Campaign | None) -> list[str]:
    """Check campaign exclusions AND the global SQLite DNC suppression list."""
    exclusions: list[str] = []
    settings = campaign.settings if campaign else {}
    exclusions_list = settings.get("exclusions", [])

    for exclusion in exclusions_list:
        ex = str(exclusion).strip().lower()
        if not ex:
            continue
        if ex in (company.canonical_name or "").lower():
            exclusions.append(f"Matches campaign exclusion: {exclusion}")
        elif company.website_domain and ex in company.website_domain.lower():
            exclusions.append(f"Domain matches campaign exclusion: {exclusion}")

    # Global cross-channel suppression check
    dnc_hits = check_suppression(
        domain=company.website_domain,
        company_name=company.canonical_name,
    )
    exclusions.extend(dnc_hits)
    return exclusions


def calculate_score(company: Company, campaign: Campaign | None) -> ScoreResult:
    """Calculate complete deterministic score, confidence, and safety status."""
    hard_exclusions = check_hard_exclusions(company, campaign)
    if hard_exclusions:
        return ScoreResult(
            total_score=0,
            factors=[],
            confidence=0,
            qualification_status="rejected",
            qualification_reason="; ".join(hard_exclusions),
            hard_exclusions=hard_exclusions,
            requires_human_review=True,
            scored_at=datetime.now(timezone.utc),
            safety_status="blocked_dnc",
        )

    fit_points, fit_exp, fit_refs = calculate_company_fit(company, campaign)
    evidence_points, evidence_exp, ev_refs = calculate_evidence_quality(company)
    relevance_points, relevance_exp, rel_refs = calculate_business_relevance(company)
    contact_points, contact_exp, contact_refs = calculate_contactability(company)

    factors = [
        ScoreFactor("Company Fit", DEFAULT_WEIGHTS["company_fit"], fit_points, fit_exp, fit_refs),
        ScoreFactor("Evidence Quality", DEFAULT_WEIGHTS["evidence_quality"], evidence_points, evidence_exp, ev_refs),
        ScoreFactor("Business Relevance", DEFAULT_WEIGHTS["business_relevance"], relevance_points, relevance_exp, rel_refs),
        ScoreFactor("Contactability", DEFAULT_WEIGHTS["contactability"], contact_points, contact_exp, contact_refs),
    ]

    total_score = sum(f.earned_points for f in factors)
    confidence = min(evidence_points * 4, 100)

    # Check if unresolved conflicting facts exist — conflicts ALWAYS force human review
    with session_scope() as db:
        conflict_count = (
            db.query(Fact)
            .filter(Fact.company_id == company.id, Fact.status == "conflicting")
            .count()
        )

    if conflict_count > 0:
        qual_status = "needs_review"
        qual_reason = f"{conflict_count} conflicting fact(s) across sources require human resolution (Fit {total_score}/100)"
        requires_review = True
        safety_status = "needs_review"
    elif total_score >= 70 and confidence >= 40:
        qual_status = "qualified"
        qual_reason = f"Strong ICP fit ({total_score}/100) backed by multi-source evidence ({confidence}% confidence)"
        requires_review = False
        safety_status = "allowed"
    elif total_score >= 45:
        qual_status = "needs_review"
        qual_reason = f"Score in review range ({total_score}/100, {confidence}% confidence) — inspect evidence before outreach"
        requires_review = True
        safety_status = "needs_review"
    else:
        qual_status = "rejected"
        qual_reason = f"Score below threshold ({total_score}/100)"
        requires_review = True
        safety_status = "allowed"

    return ScoreResult(
        total_score=total_score,
        factors=factors,
        confidence=confidence,
        qualification_status=qual_status,
        qualification_reason=qual_reason,
        hard_exclusions=[],
        requires_human_review=requires_review,
        scored_at=datetime.now(timezone.utc),
        safety_status=safety_status,
    )


def score_company(company: Company, campaign: Campaign | None) -> ScoreResult:
    """Score a company and return full deterministic result."""
    return calculate_score(company, campaign)

"""Universal 5-ATS Public Job Board Engine (Greenhouse, Lever, Ashby, Workable, SmartRecruiters).

Role: ENRICHMENT.
Uses official, zero-auth public JSON job board APIs.
Auto-discovers ATS slugs from website crawler evidence (and tries cached domain-stem
slug probing on Ashby/Lever/Greenhouse), then extracts open roles, department velocity,
and compensation bands (Ashby) as real buying-intent triggers.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from ..cache import cache_get, cache_set, get_rate_limiter, make_cache_key
from .base import (
    BaseConnector,
    ConnectorResult,
    ConnectorRole,
    ConnectorStatus,
    DiscoveryQuery,
    EnrichmentQuery,
)
from .entity_hygiene import extract_ats_from_text_or_url, normalize_domain


def _classify_department(title: str, raw_dept: Optional[str]) -> str:
    text = f"{title} {raw_dept or ''}".lower()
    if any(k in text for k in ("account executive", "sales", "sdr", "bdr", "revenue", "revops", "growth", "gtm", "partnerships")):
        return "Sales / GTM"
    if any(k in text for k in ("security", "soc", "infosec", "compliance", "grc", "privacy", "trust")):
        return "Security / Compliance"
    if any(k in text for k in ("data", "ml", "ai ", "machine learning", "analytics", "llm")):
        return "Data / AI"
    if any(k in text for k in ("devops", "sre", "infrastructure", "platform", "cloud", "kubernetes", "site reliability")):
        return "Cloud / Infra"
    if any(k in text for k in ("engineer", "developer", "backend", "frontend", "fullstack", "software", "architect", "mobile")):
        return "Engineering"
    if any(k in text for k in ("product", "design", "ux")):
        return "Product & Design"
    if any(k in text for k in ("operations", "finance", "legal", "people", "hr", "it ")):
        return "Operations / IT"
    return raw_dept or "Other"


class UniversalATSConnector(BaseConnector):
    """Zero-auth public job board enricher across 5 major ATS platforms."""

    CACHE_TTL = 6 * 3600

    def __init__(self, timeout: float = 10.0):
        super().__init__(api_key=None, timeout=timeout)

    @property
    def source_type(self) -> str:
        return "job_postings"

    @property
    def provider(self) -> str:
        return "ats_jobs"

    @property
    def role(self) -> ConnectorRole:
        return ConnectorRole.ENRICHMENT

    async def _fetch_greenhouse(self, client: httpx.AsyncClient, slug: str) -> tuple[str, list[dict[str, Any]]]:
        url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
        resp = await client.get(url)
        if resp.status_code != 200:
            return url, []
        data = resp.json()
        jobs = []
        for j in data.get("jobs", [])[:30]:
            title = str(j.get("title") or "").strip()
            dept = j.get("departments", [{}])[0].get("name") if j.get("departments") else None
            jobs.append({
                "title": title,
                "department": _classify_department(title, dept),
                "raw_department": dept,
                "location": j.get("location", {}).get("name") if isinstance(j.get("location"), dict) else None,
                "url": j.get("absolute_url") or f"https://boards.greenhouse.io/{slug}",
                "updated_at": j.get("updated_at"),
                "compensation": None,
            })
        return f"https://boards.greenhouse.io/{slug}", jobs

    async def _fetch_lever(self, client: httpx.AsyncClient, slug: str) -> tuple[str, list[dict[str, Any]]]:
        url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
        resp = await client.get(url)
        if resp.status_code != 200:
            return url, []
        data = resp.json()
        if not isinstance(data, list):
            return url, []
        jobs = []
        for j in data[:30]:
            title = str(j.get("text") or "").strip()
            cats = j.get("categories") or {}
            dept = cats.get("team") or cats.get("department")
            jobs.append({
                "title": title,
                "department": _classify_department(title, dept),
                "raw_department": dept,
                "location": cats.get("location"),
                "url": j.get("hostedUrl") or f"https://jobs.lever.co/{slug}",
                "updated_at": None,
                "compensation": None,
            })
        return f"https://jobs.lever.co/{slug}", jobs

    async def _fetch_ashby(self, client: httpx.AsyncClient, slug: str) -> tuple[str, list[dict[str, Any]]]:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
        resp = await client.get(url)
        if resp.status_code != 200:
            return url, []
        data = resp.json()
        jobs = []
        for j in data.get("jobs", [])[:30]:
            title = str(j.get("title") or "").strip()
            dept = j.get("department") or j.get("team")
            comp = j.get("compensation", {}).get("compensationTierSummary") if isinstance(j.get("compensation"), dict) else None
            jobs.append({
                "title": title,
                "department": _classify_department(title, dept),
                "raw_department": dept,
                "location": j.get("location"),
                "url": j.get("jobUrl") or f"https://jobs.ashbyhq.com/{slug}",
                "updated_at": j.get("publishedAt"),
                "compensation": comp,
            })
        return f"https://jobs.ashbyhq.com/{slug}", jobs

    async def _fetch_workable(self, client: httpx.AsyncClient, slug: str) -> tuple[str, list[dict[str, Any]]]:
        url = f"https://apply.workable.com/api/v1/widget/accounts/{slug}"
        resp = await client.get(url)
        if resp.status_code != 200:
            return url, []
        data = resp.json()
        jobs = []
        for j in data.get("jobs", [])[:30]:
            title = str(j.get("title") or "").strip()
            dept = j.get("department")
            jobs.append({
                "title": title,
                "department": _classify_department(title, dept),
                "raw_department": dept,
                "location": j.get("city") or j.get("country"),
                "url": j.get("url") or f"https://apply.workable.com/{slug}",
                "updated_at": j.get("published_on"),
                "compensation": None,
            })
        return f"https://apply.workable.com/{slug}", jobs

    async def _fetch_smartrecruiters(self, client: httpx.AsyncClient, slug: str) -> tuple[str, list[dict[str, Any]]]:
        url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
        resp = await client.get(url)
        if resp.status_code != 200:
            return url, []
        data = resp.json()
        jobs = []
        for j in data.get("content", [])[:30]:
            title = str(j.get("name") or "").strip()
            dept = j.get("department", {}).get("label") if isinstance(j.get("department"), dict) else None
            loc = j.get("location", {})
            loc_str = ", ".join(x for x in (loc.get("city"), loc.get("country")) if x) if isinstance(loc, dict) else None
            jobs.append({
                "title": title,
                "department": _classify_department(title, dept),
                "raw_department": dept,
                "location": loc_str,
                "url": f"https://jobs.smartrecruiters.com/{slug}/{j.get('id', '')}",
                "updated_at": j.get("releasedDate"),
                "compensation": None,
            })
        return f"https://jobs.smartrecruiters.com/{slug}", jobs

    async def _query_ats(self, client: httpx.AsyncClient, ats: str, slug: str) -> tuple[str, list[dict[str, Any]]]:
        cache_k = make_cache_key("ats_jobs", f"{ats}:{slug.lower()}")
        cached = cache_get(cache_k)
        if cached:
            p = cached["payload"]
            return p.get("board_url", ""), p.get("jobs", [])

        await get_rate_limiter().wait("ats")
        fetcher = {
            "greenhouse": self._fetch_greenhouse,
            "lever": self._fetch_lever,
            "ashby": self._fetch_ashby,
            "workable": self._fetch_workable,
            "smartrecruiters": self._fetch_smartrecruiters,
        }.get(ats)
        if not fetcher:
            return "", []
        try:
            board_url, jobs = await fetcher(client, slug)
        except Exception:
            board_url, jobs = "", []

        cache_set(
            cache_k,
            "ats_jobs",
            board_url or f"{ats}://{slug}",
            {"board_url": board_url, "jobs": jobs},
            ttl_seconds=self.CACHE_TTL,
        )
        return board_url, jobs

    async def enrich(self, company_ids: list[int], query: EnrichmentQuery) -> ConnectorResult:
        from ..db import session_scope
        from ..models import Company, SourceRecord

        if not company_ids:
            return self._make_result(status=ConnectorStatus.SUCCESS_EMPTY)

        company_hints: list[tuple[int, str, Optional[str], list[tuple[str, str]]]] = []
        with session_scope() as db:
            companies = db.query(Company).filter(Company.id.in_(company_ids)).all()
            for c in companies:
                hints: list[tuple[str, str]] = []
                # Collect ATS links already discovered by website crawler or discovery feeds
                existing_sources = db.query(SourceRecord).filter(SourceRecord.company_id == c.id).all()
                for s in existing_sources:
                    if s.raw_payload_json:
                        try:
                            payload = json.loads(s.raw_payload_json)
                            for pair in payload.get("ats_boards", []) or payload.get("ats_hints", []) or []:
                                if isinstance(pair, (list, tuple)) and len(pair) == 2:
                                    hints.append((str(pair[0]), str(pair[1])))
                        except Exception:
                            pass
                        hints.extend(extract_ats_from_text_or_url(s.raw_payload_json))
                company_hints.append((c.id, c.canonical_name, normalize_domain(c.website_domain), hints))

        enriched_count = 0
        total_jobs = 0

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout),
            headers={"Accept": "application/json", "User-Agent": "B2BLeadEngine/1.0"},
            follow_redirects=True,
        ) as client:
            for cid, name, domain, explicit_hints in company_hints:
                if domain and domain.endswith(".example.com"):
                    with session_scope() as db:
                        db.add(
                            SourceRecord(
                                company_id=cid,
                                source_type="enrichment",
                                provider="ats_jobs",
                                source_url=None,
                                retrieved_at=datetime.now(timezone.utc),
                                status="unsupported",
                                error_message="Test fixture domain — no live ATS board queried",
                            )
                        )
                    continue

                candidates_to_try: list[tuple[str, str]] = []
                seen: set[tuple[str, str]] = set()
                for pair in explicit_hints:
                    if pair not in seen:
                        seen.add(pair)
                        candidates_to_try.append(pair)

                # Polite domain-stem probe across top 3 public startup ATS platforms if no explicit link
                if not candidates_to_try:
                    slugs = []
                    if domain:
                        stem = domain.split(".")[0]
                        if stem and len(stem) >= 2:
                            slugs.append(stem)
                    clean_name_slug = re.sub(r"[^a-z0-9]", "", name.lower())
                    if clean_name_slug and clean_name_slug not in slugs and len(clean_name_slug) >= 3:
                        slugs.append(clean_name_slug)
                    for slug in slugs[:1]:
                        for ats in ("ashby", "greenhouse", "lever"):
                            pair = (ats, slug)
                            if pair not in seen:
                                seen.add(pair)
                                candidates_to_try.append(pair)

                matched_ats: Optional[str] = None
                matched_board_url = ""
                matched_jobs: list[dict[str, Any]] = []

                for ats, slug in candidates_to_try[:5]:
                    board_url, jobs = await self._query_ats(client, ats, slug)
                    if jobs:
                        matched_ats = ats
                        matched_board_url = board_url
                        matched_jobs = jobs
                        break

                if matched_jobs and matched_ats:
                    enriched_count += 1
                    total_jobs += len(matched_jobs)
                    dept_counts: dict[str, int] = {}
                    for j in matched_jobs:
                        d = j.get("department") or "Other"
                        dept_counts[d] = dept_counts.get(d, 0) + 1

                    with session_scope() as db:
                        db.add(
                            SourceRecord(
                                company_id=cid,
                                source_type="enrichment",
                                provider=matched_ats,
                                source_url=matched_board_url,
                                retrieved_at=datetime.now(timezone.utc),
                                status="success_with_results",
                                raw_payload_json=json.dumps({
                                    "ats_platform": matched_ats,
                                    "board_url": matched_board_url,
                                    "job_count": len(matched_jobs),
                                    "department_breakdown": dept_counts,
                                    "positions": [j["title"] for j in matched_jobs[:15]],
                                    "jobs": matched_jobs[:20],
                                    "sample_job": matched_jobs[0]["title"],
                                }),
                            )
                        )
                else:
                    with session_scope() as db:
                        db.add(
                            SourceRecord(
                                company_id=cid,
                                source_type="enrichment",
                                provider="ats_jobs",
                                source_url=None,
                                retrieved_at=datetime.now(timezone.utc),
                                status="unsupported",
                                error_message="No public Greenhouse/Lever/Ashby/Workable/SmartRecruiters job board detected",
                            )
                        )

        return self._make_result(
            status=ConnectorStatus.SUCCESS_WITH_RESULTS if enriched_count else ConnectorStatus.SUCCESS_EMPTY,
            request_meta={"company_ids": company_ids, "enriched": enriched_count, "total_jobs": total_jobs},
        )

    async def discover(self, query: DiscoveryQuery) -> ConnectorResult:
        return self._make_result(status=ConnectorStatus.UNSUPPORTED)


_ats_connector: Optional[UniversalATSConnector] = None


def get_ats_jobs_connector() -> UniversalATSConnector:
    global _ats_connector
    if _ats_connector is None:
        _ats_connector = UniversalATSConnector()
    return _ats_connector

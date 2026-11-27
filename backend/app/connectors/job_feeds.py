"""Free Public Job-Feed Discovery connectors (Remotive + Arbeitnow).

Role: DISCOVERY (with real hiring intent signals).
Both APIs are 100% free with no API key required. Responses are cached in SQLite
to respect polite fetch intervals, and ATS URLs are properly detected instead of
polluting company domains with job-board hosts.
"""

from __future__ import annotations

import re
from typing import Any, Optional

import httpx

from ..cache import cache_get, cache_set, make_cache_key
from .base import (
    BaseConnector,
    CandidateCompany,
    ConnectorResult,
    ConnectorRole,
    ConnectorStatus,
    DiscoveryQuery,
    EnrichmentQuery,
)
from .entity_hygiene import extract_ats_from_text_or_url, is_aggregator_domain, normalize_domain


class RemotiveConnector(BaseConnector):
    """Remotive public remote-tech job board API (https://remotive.com/api/remote-jobs)."""

    API_URL = "https://remotive.com/api/remote-jobs"
    CACHE_TTL = 1800  # 30 min

    def __init__(self, timeout: float = 15.0):
        super().__init__(api_key=None, timeout=timeout)

    @property
    def source_type(self) -> str:
        return "job_feed"

    @property
    def provider(self) -> str:
        return "remotive"

    @property
    def role(self) -> ConnectorRole:
        return ConnectorRole.DISCOVERY

    async def _fetch_jobs(self) -> list[dict[str, Any]]:
        params = {"category": "software-dev", "limit": 100}
        key = make_cache_key("remotive", self.API_URL, params)
        cached = cache_get(key)
        if cached and isinstance(cached.get("payload"), list):
            return cached["payload"]

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout),
            headers={"Accept": "application/json", "User-Agent": "B2BLeadEngine/1.0"},
        ) as client:
            resp = await client.get(self.API_URL, params=params)
            resp.raise_for_status()
            jobs = resp.json().get("jobs", [])

        compact = [
            {
                "company_name": str(j.get("company_name") or "").strip(),
                "title": str(j.get("title") or "").strip(),
                "category": str(j.get("category") or "").strip(),
                "tags": j.get("tags") or [],
                "location": str(j.get("candidate_required_location") or "").strip(),
                "url": str(j.get("url") or "").strip(),
                "publication_date": j.get("publication_date"),
                "description": re.sub(r"<[^>]+>", " ", str(j.get("description") or ""))[:400],
            }
            for j in jobs
            if isinstance(j, dict) and j.get("company_name")
        ]
        cache_set(key, "remotive", self.API_URL, compact, ttl_seconds=self.CACHE_TTL)
        return compact

    async def discover(self, query: DiscoveryQuery) -> ConnectorResult:
        try:
            jobs = await self._fetch_jobs()
        except Exception as exc:
            return self._make_result(
                status=ConnectorStatus.FAILED,
                error_code="fetch_failed",
                error_message=f"Remotive fetch failed: {exc}",
            )

        grouped: dict[str, list[dict[str, Any]]] = {}
        for j in jobs:
            grouped.setdefault(j["company_name"].lower(), []).append(j)

        q_countries = [c.strip().lower() for c in query.countries if c.strip()]
        q_sectors = [s.strip().lower() for s in query.sectors if s.strip()]
        candidates: list[CandidateCompany] = []

        for _ckey, items in grouped.items():
            if len(candidates) >= query.max_results:
                break
            rep = items[0]
            loc = rep.get("location", "").lower()
            country: Optional[str] = None
            if "usa" in loc or "united states" in loc or "us only" in loc or "north america" in loc:
                country = "United States"
            elif "uk" in loc or "united kingdom" in loc:
                country = "United Kingdom"
            elif "europe" in loc or "germany" in loc:
                country = "Germany" if "germany" in loc else None

            if q_countries and country and country.lower() not in q_countries:
                if "worldwide" not in loc and "anywhere" not in loc:
                    continue

            haystack = " ".join(
                [rep.get("title", ""), rep.get("category", ""), " ".join(rep.get("tags", [])), rep.get("description", "")]
            ).lower()
            if q_sectors and not any(s in haystack for s in q_sectors + ["software", "saas", "engineering", "data", "cloud"]):
                continue

            # Extract any non-aggregator domain mentioned in description
            domain = None
            for match in re.finditer(r"https?://([A-Za-z0-9.-]+\.[a-z]{2,})", rep.get("description", "")):
                cand = normalize_domain(match.group(1))
                if cand and not is_aggregator_domain(cand):
                    domain = cand
                    break

            candidates.append(
                CandidateCompany(
                    name=rep["company_name"],
                    website_domain=domain,
                    country=country,
                    sector=", ".join(rep.get("tags", [])[:4]) or "software",
                    source_url=rep.get("url"),
                    snippet=f"Actively hiring on Remotive: {rep['title']} ({len(items)} open role(s)). Location: {rep.get('location') or 'Remote'}",
                    provider_meta={
                        "job_count": len(items),
                        "positions": [i["title"] for i in items[:8]],
                        "location_raw": rep.get("location"),
                        "published_at": rep.get("publication_date"),
                    },
                )
            )

        return self._make_result(
            status=ConnectorStatus.SUCCESS_WITH_RESULTS if candidates else ConnectorStatus.SUCCESS_EMPTY,
            candidates=candidates,
            request_meta={"jobs_scanned": len(jobs), "returned": len(candidates)},
        )

    async def enrich(self, company_ids: list[int], query: EnrichmentQuery) -> ConnectorResult:
        return self._make_result(status=ConnectorStatus.UNSUPPORTED)


class ArbeitnowConnector(BaseConnector):
    """Arbeitnow public job board API (great for UK & EU B2B tech companies, zero auth)."""

    API_URL = "https://www.arbeitnow.com/api/job-board-api"
    CACHE_TTL = 1800

    def __init__(self, timeout: float = 15.0):
        super().__init__(api_key=None, timeout=timeout)

    @property
    def source_type(self) -> str:
        return "job_feed"

    @property
    def provider(self) -> str:
        return "arbeitnow"

    @property
    def role(self) -> ConnectorRole:
        return ConnectorRole.DISCOVERY

    async def _fetch_jobs(self) -> list[dict[str, Any]]:
        key = make_cache_key("arbeitnow", self.API_URL)
        cached = cache_get(key)
        if cached and isinstance(cached.get("payload"), list):
            return cached["payload"]

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout),
            headers={"Accept": "application/json", "User-Agent": "B2BLeadEngine/1.0"},
        ) as client:
            resp = await client.get(self.API_URL)
            resp.raise_for_status()
            rows = resp.json().get("data", [])

        compact = [
            {
                "company_name": str(j.get("company_name") or "").strip(),
                "title": str(j.get("title") or "").strip(),
                "tags": j.get("tags") or [],
                "location": str(j.get("location") or "").strip(),
                "remote": bool(j.get("remote")),
                "url": str(j.get("url") or "").strip(),
            }
            for j in rows
            if isinstance(j, dict) and j.get("company_name")
        ]
        cache_set(key, "arbeitnow", self.API_URL, compact, ttl_seconds=self.CACHE_TTL)
        return compact

    async def discover(self, query: DiscoveryQuery) -> ConnectorResult:
        # Primarily useful for European/UK campaigns; skip if US-only to keep signal high
        q_countries = [c.strip().lower() for c in query.countries if c.strip()]
        eu_targets = {"germany", "united kingdom", "uk", "netherlands", "france", "europe"}
        if q_countries and not any(c in eu_targets for c in q_countries):
            return self._make_result(
                status=ConnectorStatus.SUCCESS_EMPTY,
                request_meta={"skipped_reason": "Campaign targets non-EU geography"},
            )

        try:
            jobs = await self._fetch_jobs()
        except Exception as exc:
            return self._make_result(
                status=ConnectorStatus.FAILED,
                error_code="fetch_failed",
                error_message=f"Arbeitnow fetch failed: {exc}",
            )

        grouped: dict[str, list[dict[str, Any]]] = {}
        for j in jobs:
            grouped.setdefault(j["company_name"].lower(), []).append(j)

        candidates: list[CandidateCompany] = []
        for _ckey, items in grouped.items():
            if len(candidates) >= query.max_results:
                break
            rep = items[0]
            loc = rep.get("location", "")
            country = "Germany" if any(k in loc.lower() for k in ("berlin", "munich", "hamburg", "germany", "deutschland", "frankfurt")) else (
                "United Kingdom" if any(k in loc.lower() for k in ("london", "uk", "united kingdom")) else None
            )
            ats = extract_ats_from_text_or_url(rep.get("url", ""))
            candidates.append(
                CandidateCompany(
                    name=rep["company_name"],
                    website_domain=None,
                    country=country,
                    city=loc or None,
                    sector=", ".join(rep.get("tags", [])[:4]) or "software",
                    source_url=rep.get("url"),
                    snippet=f"Hiring in {loc or 'EU'}: {rep['title']} ({len(items)} open role(s)).",
                    provider_meta={
                        "job_count": len(items),
                        "positions": [i["title"] for i in items[:8]],
                        "ats_hints": ats,
                    },
                )
            )

        return self._make_result(
            status=ConnectorStatus.SUCCESS_WITH_RESULTS if candidates else ConnectorStatus.SUCCESS_EMPTY,
            candidates=candidates,
            request_meta={"jobs_scanned": len(jobs), "returned": len(candidates)},
        )

    async def enrich(self, company_ids: list[int], query: EnrichmentQuery) -> ConnectorResult:
        return self._make_result(status=ConnectorStatus.UNSUPPORTED)


_remotive_connector: Optional[RemotiveConnector] = None
_arbeitnow_connector: Optional[ArbeitnowConnector] = None


def get_remotive_connector() -> RemotiveConnector:
    global _remotive_connector
    if _remotive_connector is None:
        _remotive_connector = RemotiveConnector()
    return _remotive_connector


def get_arbeitnow_connector() -> ArbeitnowConnector:
    global _arbeitnow_connector
    if _arbeitnow_connector is None:
        _arbeitnow_connector = ArbeitnowConnector()
    return _arbeitnow_connector

"""Y Combinator Open Dataset connector (https://yc-oss.github.io/api).

Role: BOTH (High-signal Discovery + 2-Source Corroboration).

Uses the community-maintained daily-synced JSON dataset hosted on GitHub Pages
(no auth, no scraping of ycombinator.com/companies, 100% respectful of robots.txt).
Provides real active B2B startups with verified domains, team sizes, locations,
industries, batch, and hiring flags.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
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
from .entity_hygiene import is_aggregator_domain, normalize_domain


US_STATES = {
    "al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga", "hi", "id",
    "il", "in", "ia", "ks", "ky", "la", "me", "md", "ma", "mi", "mn", "ms",
    "mo", "mt", "ne", "nv", "nh", "nj", "nm", "ny", "nc", "nd", "oh", "ok",
    "or", "pa", "ri", "sc", "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv",
    "wi", "wy", "dc",
}

COUNTRY_MATCHERS: dict[str, tuple[str, ...]] = {
    "united states": ("united states", "usa", ", us", "san francisco", "new york", "austin", "boston", "seattle", "los angeles", "chicago", "palo alto", "mountain view", "miami", "denver", "atlanta"),
    "united kingdom": ("united kingdom", "london", "england", "uk", "manchester", "cambridge, uk", "edinburgh"),
    "canada": ("canada", "toronto", "vancouver", "montreal", "ottawa", "waterloo"),
    "germany": ("germany", "berlin", "munich", "hamburg", "frankfurt"),
    "france": ("france", "paris", "lyon"),
    "netherlands": ("netherlands", "amsterdam", "rotterdam"),
    "india": ("india", "bengaluru", "bangalore", "mumbai", "delhi", "hyderabad", "pune"),
    "singapore": ("singapore",),
    "australia": ("australia", "sydney", "melbourne"),
}


class YCOSSConnector(BaseConnector):
    """Free zero-auth Y Combinator Open Dataset connector (discovery + corroboration)."""

    API_URL = "https://yc-oss.github.io/api/companies/all.json"
    CACHE_TTL = 24 * 3600  # 24 hours

    def __init__(self, timeout: float = 20.0):
        super().__init__(api_key=None, timeout=timeout)
        self._memory_cache: Optional[list[dict[str, Any]]] = None

    @property
    def source_type(self) -> str:
        return "open_dataset"

    @property
    def provider(self) -> str:
        return "yc_oss"

    @property
    def role(self) -> ConnectorRole:
        return ConnectorRole.BOTH

    async def _load_dataset(self) -> list[dict[str, Any]]:
        if self._memory_cache is not None:
            return self._memory_cache

        key = make_cache_key("yc_oss", self.API_URL)
        cached = cache_get(key)
        if cached and isinstance(cached.get("payload"), list):
            self._memory_cache = cached["payload"]
            return self._memory_cache

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout),
            headers={"Accept": "application/json", "User-Agent": "B2BLeadEngine/1.0"},
            follow_redirects=True,
        ) as client:
            resp = await client.get(self.API_URL)
            resp.raise_for_status()
            data = resp.json()

        if not isinstance(data, list):
            return []

        # Trim to compact fields before caching in SQLite to keep DB lean
        compact: list[dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            status = str(item.get("status") or "").strip()
            if status and status.lower() not in {"active", "public"}:
                continue
            website = str(item.get("website") or "").strip()
            domain = normalize_domain(website)
            if not domain or is_aggregator_domain(domain):
                continue
            compact.append({
                "name": str(item.get("name") or "").strip(),
                "slug": str(item.get("slug") or "").strip(),
                "website": website,
                "domain": domain,
                "one_liner": str(item.get("one_liner") or "").strip(),
                "long_description": str(item.get("long_description") or "")[:400].strip(),
                "team_size": item.get("team_size"),
                "all_locations": str(item.get("all_locations") or "").strip(),
                "industry": str(item.get("industry") or "").strip(),
                "subindustry": str(item.get("subindustry") or "").strip(),
                "industries": item.get("industries") or [],
                "tags": item.get("tags") or [],
                "batch": str(item.get("batch") or "").strip(),
                "isHiring": bool(item.get("isHiring")),
                "url": str(item.get("url") or f"https://www.ycombinator.com/companies/{item.get('slug', '')}").strip(),
            })

        cache_set(key, "yc_oss", self.API_URL, compact, ttl_seconds=self.CACHE_TTL)
        self._memory_cache = compact
        return compact

    @staticmethod
    def _infer_country(location: str) -> Optional[str]:
        loc = f" {(location or '').lower()} "
        if not loc.strip():
            return None
        for country, tokens in COUNTRY_MATCHERS.items():
            if any(tok in loc for tok in tokens):
                return country.title()
        parts = [p.strip() for p in re.split(r"[,;/\s]+", loc) if p.strip()]
        if any(p in US_STATES for p in parts):
            return "United States"
        return None

    async def discover(self, query: DiscoveryQuery) -> ConnectorResult:
        request_meta = {
            "countries": query.countries,
            "sectors": query.sectors,
            "employee_min": query.employee_min,
            "employee_max": query.employee_max,
            "max_results": query.max_results,
        }
        try:
            dataset = await self._load_dataset()
        except Exception as exc:
            return self._make_result(
                status=ConnectorStatus.FAILED,
                candidates=[],
                error_code="fetch_failed",
                error_message=f"YC Open Dataset fetch failed: {exc}",
                request_meta=request_meta,
            )

        q_countries = [c.strip().lower() for c in query.countries if c.strip()]
        q_sectors = [s.strip().lower() for s in query.sectors if s.strip()]
        scored: list[tuple[int, dict[str, Any], Optional[str]]] = []

        for item in dataset:
            if not item.get("name") or not item.get("domain"):
                continue

            country = self._infer_country(item.get("all_locations", ""))
            if q_countries:
                if not country or country.lower() not in q_countries:
                    continue

            team_size = item.get("team_size")
            if isinstance(team_size, (int, float)) and team_size > 0:
                ts = int(team_size)
                if query.employee_min is not None and ts < max(1, query.employee_min // 2):
                    continue
                if query.employee_max is not None and ts > query.employee_max * 2:
                    continue
            else:
                ts = None

            haystack = " ".join([
                item.get("industry", ""),
                item.get("subindustry", ""),
                " ".join(str(x) for x in item.get("industries", [])),
                " ".join(str(x) for x in item.get("tags", [])),
                item.get("one_liner", ""),
                item.get("long_description", ""),
            ]).lower()

            sector_hits = 0
            if q_sectors:
                sector_hits = sum(1 for kw in q_sectors if kw in haystack)
                if sector_hits == 0:
                    continue

            # Rank active hiring companies and exact employee-bracket matches highest
            rank = sector_hits * 10
            if item.get("isHiring"):
                rank += 15
            if ts is not None:
                if (query.employee_min is None or ts >= query.employee_min) and (
                    query.employee_max is None or ts <= query.employee_max
                ):
                    rank += 20
            if "b2b" in haystack:
                rank += 8
            scored.append((rank, item, country))

        scored.sort(key=lambda row: row[0], reverse=True)
        candidates: list[CandidateCompany] = []
        for _rank, item, country in scored[: query.max_results]:
            ts = int(item["team_size"]) if isinstance(item.get("team_size"), (int, float)) and item["team_size"] > 0 else None
            hq_city = item.get("all_locations", "").split(";")[0].strip() or None
            sector_val = item.get("subindustry") or item.get("industry") or ", ".join(item.get("industries", [])[:2]) or "B2B Software"
            candidates.append(
                CandidateCompany(
                    name=item["name"],
                    website_domain=item["domain"],
                    country=country,
                    city=hq_city,
                    sector=sector_val[:180],
                    employee_min=ts,
                    employee_max=ts,
                    source_url=item.get("url"),
                    snippet=item.get("one_liner") or item.get("long_description") or None,
                    provider_meta={
                        "yc_batch": item.get("batch"),
                        "yc_slug": item.get("slug"),
                        "yc_industry": item.get("industry"),
                        "yc_subindustry": item.get("subindustry"),
                        "yc_is_hiring": item.get("isHiring"),
                        "yc_all_locations": item.get("all_locations"),
                        "yc_tags": item.get("tags", [])[:8],
                    },
                )
            )

        return self._make_result(
            status=ConnectorStatus.SUCCESS_WITH_RESULTS if candidates else ConnectorStatus.SUCCESS_EMPTY,
            candidates=candidates,
            request_meta={**request_meta, "dataset_size": len(dataset), "matched": len(scored)},
        )

    async def enrich(self, company_ids: list[int], query: EnrichmentQuery) -> ConnectorResult:
        """Corroborate discovered companies against the YC Open Dataset by exact domain."""
        from ..db import session_scope
        from ..models import Company, SourceRecord

        if not company_ids:
            return self._make_result(status=ConnectorStatus.SUCCESS_EMPTY)

        try:
            dataset = await self._load_dataset()
        except Exception as exc:
            return self._make_result(
                status=ConnectorStatus.FAILED,
                error_code="fetch_failed",
                error_message=str(exc),
            )

        by_domain = {item["domain"]: item for item in dataset if item.get("domain")}
        matched_count = 0

        with session_scope() as db:
            companies = db.query(Company).filter(Company.id.in_(company_ids)).all()
            for company in companies:
                dom = normalize_domain(company.website_domain)
                hit = by_domain.get(dom) if dom else None
                if hit:
                    matched_count += 1
                    country = self._infer_country(hit.get("all_locations", ""))
                    db.add(
                        SourceRecord(
                            company_id=company.id,
                            source_type="enrichment",
                            provider="yc_oss",
                            source_url=hit.get("url"),
                            retrieved_at=datetime.now(timezone.utc),
                            status="success_with_results",
                            raw_payload_json=json.dumps({
                                "name": hit.get("name"),
                                "domain": hit.get("domain"),
                                "country": country,
                                "hq_city": hit.get("all_locations", "").split(";")[0].strip() or None,
                                "sector": hit.get("subindustry") or hit.get("industry"),
                                "team_size": hit.get("team_size"),
                                "batch": hit.get("batch"),
                                "is_hiring": hit.get("isHiring"),
                                "one_liner": hit.get("one_liner"),
                            }),
                        )
                    )

        return self._make_result(
            status=ConnectorStatus.SUCCESS_WITH_RESULTS if matched_count else ConnectorStatus.SUCCESS_EMPTY,
            request_meta={"company_ids": company_ids, "matched": matched_count},
        )


_yc_oss_connector: Optional[YCOSSConnector] = None


def get_yc_oss_connector() -> YCOSSConnector:
    global _yc_oss_connector
    if _yc_oss_connector is None:
        _yc_oss_connector = YCOSSConnector()
    return _yc_oss_connector

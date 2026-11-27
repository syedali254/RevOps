"""GLEIF Global Legal Entity Identifier (LEI) API v1 connector (https://api.gleif.org/api/v1).

Role: ENRICHMENT (Corporate Registry & Legal Identity Corroboration).
100% free, zero auth, 60 req/min polite rate limit, cached 24h in SQLite.
Replaces paid OpenCorporates for legal-entity status, jurisdiction, & HQ corroboration.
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
from .entity_hygiene import normalize_domain


_COUNTRY_ISO2 = {
    "united states": "US",
    "usa": "US",
    "united kingdom": "GB",
    "uk": "GB",
    "canada": "CA",
    "germany": "DE",
    "france": "FR",
    "netherlands": "NL",
    "india": "IN",
    "singapore": "SG",
    "australia": "AU",
}

_ISO2_COUNTRY = {
    "US": "United States",
    "GB": "United Kingdom",
    "CA": "Canada",
    "DE": "Germany",
    "FR": "France",
    "NL": "Netherlands",
    "IN": "India",
    "SG": "Singapore",
    "AU": "Australia",
    "IE": "Ireland",
    "CH": "Switzerland",
    "SE": "Sweden",
}

_LEGAL_SUFFIX_RE = re.compile(r"\b(inc\.?|llc\.?|ltd\.?|corp\.?|corporation|co\.?|gmbh|plc|sas|bv|pte\.?)\b", re.IGNORECASE)


def _strip_legal_suffix(name: str) -> str:
    return re.sub(r"\s+", " ", _LEGAL_SUFFIX_RE.sub("", name or "")).strip(" ,.-").lower()


class GLEIFConnector(BaseConnector):
    """Free zero-auth GLEIF API v1 corporate registry corroborator."""

    API_URL = "https://api.gleif.org/api/v1/lei-records"
    CACHE_TTL = 24 * 3600

    def __init__(self, timeout: float = 12.0):
        super().__init__(api_key=None, timeout=timeout)

    @property
    def source_type(self) -> str:
        return "corporate_registry"

    @property
    def provider(self) -> str:
        return "gleif"

    @property
    def role(self) -> ConnectorRole:
        return ConnectorRole.ENRICHMENT

    async def _lookup(self, company_name: str, country: Optional[str]) -> Optional[dict[str, Any]]:
        params: dict[str, Any] = {
            "filter[entity.legalName]": company_name,
            "page[size]": 5,
        }
        iso2 = _COUNTRY_ISO2.get((country or "").strip().lower())
        if iso2:
            params["filter[entity.legalAddress.country]"] = iso2

        key = make_cache_key("gleif", self.API_URL, params)
        cached = cache_get(key)
        if cached:
            return cached["payload"]

        await get_rate_limiter().wait("gleif")
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout),
            headers={"Accept": "application/vnd.api+json", "User-Agent": "B2BLeadEngine/1.0"},
        ) as client:
            resp = await client.get(self.API_URL, params=params)
            if resp.status_code != 200:
                return None
            records = resp.json().get("data", [])

        target_core = _strip_legal_suffix(company_name)
        best: Optional[dict[str, Any]] = None
        for rec in records:
            attrs = rec.get("attributes") or {}
            entity = attrs.get("entity") or {}
            legal_name = (entity.get("legalName") or {}).get("name") or ""
            if _strip_legal_suffix(legal_name) == target_core:
                hq = entity.get("headquartersAddress") or entity.get("legalAddress") or {}
                c_code = hq.get("country")
                lei = rec.get("id")
                best = {
                    "lei": lei,
                    "legal_name": legal_name,
                    "status": entity.get("status"),
                    "jurisdiction": entity.get("jurisdiction"),
                    "country_code": c_code,
                    "country": _ISO2_COUNTRY.get(c_code, c_code),
                    "hq_city": hq.get("city"),
                    "hq_region": hq.get("region"),
                    "record_url": f"https://search.gleif.org/#/record/{lei}",
                }
                break

        cache_set(key, "gleif", self.API_URL, best or {}, ttl_seconds=self.CACHE_TTL)
        return best

    async def enrich(self, company_ids: list[int], query: EnrichmentQuery) -> ConnectorResult:
        from ..db import session_scope
        from ..models import Company, SourceRecord

        if not company_ids:
            return self._make_result(status=ConnectorStatus.SUCCESS_EMPTY)

        with session_scope() as db:
            companies = db.query(Company).filter(Company.id.in_(company_ids)).all()
            targets = [(c.id, c.canonical_name, c.country, normalize_domain(c.website_domain)) for c in companies]

        enriched = 0
        for cid, name, country, domain in targets:
            if domain and domain.endswith(".example.com"):
                with session_scope() as db:
                    db.add(
                        SourceRecord(
                            company_id=cid,
                            source_type="enrichment",
                            provider="gleif",
                            source_url=None,
                            retrieved_at=datetime.now(timezone.utc),
                            status="unsupported",
                            error_message="Test fixture domain — skipped live GLEIF lookup",
                        )
                    )
                continue

            try:
                hit = await self._lookup(name, country)
            except Exception as exc:
                with session_scope() as db:
                    db.add(
                        SourceRecord(
                            company_id=cid,
                            source_type="enrichment",
                            provider="gleif",
                            source_url=None,
                            retrieved_at=datetime.now(timezone.utc),
                            status="failed",
                            error_message=str(exc),
                        )
                    )
                continue

            if hit and hit.get("lei"):
                enriched += 1
                with session_scope() as db:
                    db.add(
                        SourceRecord(
                            company_id=cid,
                            source_type="enrichment",
                            provider="gleif",
                            source_url=hit["record_url"],
                            retrieved_at=datetime.now(timezone.utc),
                            status="success_with_results",
                            raw_payload_json=json.dumps(hit),
                        )
                    )
            else:
                with session_scope() as db:
                    db.add(
                        SourceRecord(
                            company_id=cid,
                            source_type="enrichment",
                            provider="gleif",
                            source_url=None,
                            retrieved_at=datetime.now(timezone.utc),
                            status="success_empty",
                            error_message="No exact legal-entity LEI match in GLEIF index",
                        )
                    )

        return self._make_result(
            status=ConnectorStatus.SUCCESS_WITH_RESULTS if enriched else ConnectorStatus.SUCCESS_EMPTY,
            request_meta={"company_ids": company_ids, "enriched": enriched},
        )

    async def discover(self, query: DiscoveryQuery) -> ConnectorResult:
        return self._make_result(status=ConnectorStatus.UNSUPPORTED)


_gleif_connector: Optional[GLEIFConnector] = None


def get_gleif_connector() -> GLEIFConnector:
    global _gleif_connector
    if _gleif_connector is None:
        _gleif_connector = GLEIFConnector()
    return _gleif_connector

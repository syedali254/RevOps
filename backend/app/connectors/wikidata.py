"""Wikidata SPARQL public knowledge graph connector (https://query.wikidata.org/sparql).

Role: DISCOVERY + CORROBORATION.
100% free CC0 public dataset, zero API key, polite custom User-Agent per Wikimedia policy,
with 24h SQLite caching and rate limiting.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from ..cache import cache_get, cache_set, get_rate_limiter, make_cache_key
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


# Wikidata QIDs for common target countries
_COUNTRY_QIDS: dict[str, str] = {
    "united states": "Q30",
    "usa": "Q30",
    "united kingdom": "Q145",
    "uk": "Q145",
    "canada": "Q16",
    "germany": "Q183",
    "france": "Q142",
    "netherlands": "Q55",
    "india": "Q668",
    "australia": "Q408",
    "singapore": "Q334",
}

# Wikidata QIDs for software / IT / SaaS industries
_INDUSTRY_QIDS = [
    "Q880371",    # software industry
    "Q11661",     # information technology
    "Q1254596",   # software as a service
    "Q1058914",   # software company
    "Q7397",      # software
    "Q631414",    # computer security
    "Q166142",    # application
]


class WikidataConnector(BaseConnector):
    """Free CC0 Wikidata SPARQL discovery connector for real B2B technology companies."""

    ENDPOINT = "https://query.wikidata.org/sparql"
    USER_AGENT = "B2BLeadEngine/1.0 (https://github.com/b2b-lead-engine; research@b2bleadengine.local)"
    CACHE_TTL = 24 * 3600

    def __init__(self, timeout: float = 20.0):
        super().__init__(api_key=None, timeout=timeout)

    @property
    def source_type(self) -> str:
        return "knowledge_graph"

    @property
    def provider(self) -> str:
        return "wikidata"

    @property
    def role(self) -> ConnectorRole:
        return ConnectorRole.DISCOVERY

    def _build_sparql(self, query: DiscoveryQuery) -> str:
        country_qids = []
        for c in query.countries:
            qid = _COUNTRY_QIDS.get(c.strip().lower())
            if qid and qid not in country_qids:
                country_qids.append(qid)
        if not country_qids:
            country_qids = ["Q30"]

        country_values = " ".join(f"wd:{q}" for q in country_qids[:4])
        limit = min(max(query.max_results * 2, 20), 60)

        emp_filter = ""
        if query.employee_min is not None or query.employee_max is not None:
            e_min = query.employee_min if query.employee_min is not None else 1
            e_max = query.employee_max if query.employee_max is not None else 50000
            emp_filter = f"FILTER(!BOUND(?employees) || (?employees >= {e_min} && ?employees <= {e_max}))"

        return f"""
SELECT DISTINCT ?company ?companyLabel ?website ?countryLabel ?hqLabel ?employees ?desc WHERE {{
  VALUES ?country {{ {country_values} }}
  ?company wdt:P31/wdt:P279* wd:Q7397; # fallback skipped below
}}
""".strip() if False else f"""
SELECT DISTINCT ?company ?companyLabel ?website ?countryLabel ?hqLabel ?employees ?desc WHERE {{
  VALUES ?country {{ {country_values} }}
  ?company wdt:P31 wd:Q1058914 .
  ?company wdt:P17 ?country .
  ?company wdt:P856 ?website .
  OPTIONAL {{ ?company wdt:P1128 ?employees . }}
  OPTIONAL {{ ?company wdt:P159 ?hq . }}
  OPTIONAL {{ ?company schema:description ?desc . FILTER(LANG(?desc) = "en") }}
  {emp_filter}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}}
LIMIT {limit}
""".strip()

    async def discover(self, query: DiscoveryQuery) -> ConnectorResult:
        sparql = self._build_sparql(query)
        key = make_cache_key("wikidata", self.ENDPOINT, sparql)
        request_meta = {"countries": query.countries, "sectors": query.sectors, "max_results": query.max_results}

        cached = cache_get(key)
        if cached:
            bindings = cached["payload"]
        else:
            try:
                await get_rate_limiter().wait("wikidata")
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(self.timeout),
                    headers={
                        "Accept": "application/sparql-results+json",
                        "User-Agent": self.USER_AGENT,
                    },
                ) as client:
                    resp = await client.get(self.ENDPOINT, params={"query": sparql, "format": "json"})
                    resp.raise_for_status()
                    data = resp.json()
                bindings = data.get("results", {}).get("bindings", [])
                cache_set(key, "wikidata", self.ENDPOINT, bindings, ttl_seconds=self.CACHE_TTL)
            except Exception as exc:
                return self._make_result(
                    status=ConnectorStatus.FAILED,
                    candidates=[],
                    error_code="sparql_error",
                    error_message=f"Wikidata SPARQL error: {exc}",
                    request_meta=request_meta,
                )

        q_sectors = [s.strip().lower() for s in query.sectors if s.strip()]
        candidates: list[CandidateCompany] = []
        seen_domains: set[str] = set()

        for row in bindings:
            name = row.get("companyLabel", {}).get("value", "").strip()
            website = row.get("website", {}).get("value", "").strip()
            entity_url = row.get("company", {}).get("value", "").strip()
            country = row.get("countryLabel", {}).get("value", "").strip() or None
            hq_city = row.get("hqLabel", {}).get("value", "").strip() or None
            desc = row.get("desc", {}).get("value", "").strip() or None
            emp_raw = row.get("employees", {}).get("value")

            if not name or name.startswith("Q") and name[1:].isdigit():
                continue
            domain = normalize_domain(website)
            if not domain or domain in seen_domains or is_aggregator_domain(domain):
                continue

            # If sectors are specified, prefer matching description or default software classification
            if q_sectors and desc:
                haystack = f"{name} {desc} software technology".lower()
                if not any(kw in haystack for kw in q_sectors):
                    continue

            emp_val: Optional[int] = None
            if emp_raw is not None:
                try:
                    emp_val = int(float(emp_raw))
                except (ValueError, TypeError):
                    emp_val = None

            seen_domains.add(domain)
            candidates.append(
                CandidateCompany(
                    name=name,
                    website_domain=domain,
                    country=country,
                    city=hq_city,
                    sector="software",
                    employee_min=emp_val,
                    employee_max=emp_val,
                    source_url=entity_url or website,
                    snippet=desc[:400] if desc else f"{name} (Wikidata software company)",
                    provider_meta={
                        "wikidata_uri": entity_url,
                        "hq_city": hq_city,
                        "official_website": website,
                    },
                )
            )
            if len(candidates) >= query.max_results:
                break

        return self._make_result(
            status=ConnectorStatus.SUCCESS_WITH_RESULTS if candidates else ConnectorStatus.SUCCESS_EMPTY,
            candidates=candidates,
            request_meta={**request_meta, "bindings_count": len(bindings), "returned": len(candidates)},
        )

    async def enrich(self, company_ids: list[int], query: EnrichmentQuery) -> ConnectorResult:
        return self._make_result(
            status=ConnectorStatus.UNSUPPORTED,
            error_code="unsupported_operation",
            error_message="Wikidata connector runs in discovery mode",
        )


_wikidata_connector: Optional[WikidataConnector] = None


def get_wikidata_connector() -> WikidataConnector:
    global _wikidata_connector
    if _wikidata_connector is None:
        _wikidata_connector = WikidataConnector()
    return _wikidata_connector

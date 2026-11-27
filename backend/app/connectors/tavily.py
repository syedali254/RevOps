"""Tavily Search API connector for entity-filtered company discovery.

Docs: https://docs.tavily.com/
Uses ICP footprint queries, aggregator exclusion lists, SQLite caching (6h),
and strict entity hygiene filtering so listicles never enter the workspace.
"""

from __future__ import annotations

import asyncio
import os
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
    is_configured,
)
from .entity_hygiene import (
    AGGREGATOR_AND_NON_COMPANY_DOMAINS,
    clean_company_name,
    is_valid_company_candidate,
    normalize_domain,
)


_TAVILY_EXCLUDE_DOMAINS = sorted(list(AGGREGATOR_AND_NON_COMPANY_DOMAINS))[:45]


class TavilySearchConnector(BaseConnector):
    """Tavily Search API connector with ICP footprint queries & entity hygiene."""

    BASE_URL = "https://api.tavily.com/search"
    CACHE_TTL = 6 * 3600

    def __init__(
        self,
        api_key: Optional[str] = None,
        timeout: float = 20.0,
        max_retries: int = 2,
    ):
        super().__init__(api_key=api_key, timeout=timeout)
        self.max_retries = max_retries
        self._client: Optional[httpx.AsyncClient] = None

    @property
    def source_type(self) -> str:
        return "web_search"

    @property
    def provider(self) -> str:
        return "tavily"

    @property
    def role(self) -> ConnectorRole:
        return ConnectorRole.DISCOVERY

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout),
                headers={"Content-Type": "application/json", "Accept": "application/json"},
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _build_query(self, query: DiscoveryQuery) -> str:
        """Build a B2B corporate-homepage footprint query (avoids listicle SEO pages)."""
        parts: list[str] = []
        if query.sectors:
            sector_terms = " OR ".join(f'"{s}"' for s in query.sectors[:3])
            parts.append(f"({sector_terms})")
        else:
            parts.append('"B2B SaaS"')
        if query.countries:
            parts.append(f'"{query.countries[0]}"')
        # Product / corporate site footprints dramatically suppress blog listicles
        parts.append('("Request a demo" OR "Book a demo" OR "Pricing" OR "SOC 2" OR "Platform")')
        parts.append("-top -best -directory -list")
        return " ".join(parts)

    def _parse_results(self, data: dict[str, Any], query: DiscoveryQuery) -> list[CandidateCompany]:
        candidates: list[CandidateCompany] = []
        seen_domains: set[str] = set()

        for idx, result in enumerate(data.get("results", [])):
            url = str(result.get("url") or "").strip()
            title = str(result.get("title") or "").strip()
            content = str(result.get("content") or "").strip()
            domain = normalize_domain(url)
            name = clean_company_name(title, domain)

            ok, _reason = is_valid_company_candidate(name, domain, url)
            if not ok or not domain or domain in seen_domains:
                continue
            seen_domains.add(domain)

            candidates.append(
                CandidateCompany(
                    name=name,
                    website_domain=domain,
                    country=None,  # Confirmed via website/GLEIF enrichment
                    sector=None,
                    employee_min=None,
                    employee_max=None,
                    source_url=url,
                    snippet=content[:500] if content else None,
                    provider_meta={
                        "tavily_result_index": idx,
                        "tavily_url": url,
                        "tavily_title": title,
                        "tavily_score": result.get("score"),
                    },
                )
            )
            if len(candidates) >= query.max_results:
                break

        return candidates

    async def discover(self, query: DiscoveryQuery) -> ConnectorResult:
        search_query = self._build_query(query)
        request_meta = {
            "query_text": search_query,
            "max_results": query.max_results,
            "fixture_mode": False,
        }

        if not is_configured(self):
            return self._make_result(
                status=ConnectorStatus.NOT_CONFIGURED,
                candidates=[],
                error_code="missing_api_key",
                error_message="TAVILY_API_KEY not configured",
                request_meta=request_meta,
            )

        cache_k = make_cache_key("tavily", self.BASE_URL, {"q": search_query, "n": min(query.max_results, 15)})
        cached = cache_get(cache_k)
        if cached and isinstance(cached.get("payload"), dict):
            data = cached["payload"]
            candidates = self._parse_results(data, query)
            return self._make_result(
                status=ConnectorStatus.SUCCESS_WITH_RESULTS if candidates else ConnectorStatus.SUCCESS_EMPTY,
                candidates=candidates,
                raw_response=data,
                request_meta={**request_meta, "cached": True},
            )

        payload = {
            "api_key": self.api_key,
            "query": search_query,
            "search_depth": "basic",
            "include_answer": False,
            "include_images": False,
            "include_raw_content": False,
            "max_results": min(max(query.max_results, 10), 15),
            "include_domains": [],
            "exclude_domains": _TAVILY_EXCLUDE_DOMAINS,
        }

        last_error: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                await get_rate_limiter().wait("tavily")
                client = await self._get_client()
                response = await client.post(self.BASE_URL, json=payload)

                if response.status_code == 429:
                    last_error = httpx.HTTPStatusError("Rate limited", request=response.request, response=response)
                    await asyncio.sleep(2**attempt)
                    continue
                if response.status_code == 401:
                    return self._make_result(
                        status=ConnectorStatus.FAILED,
                        candidates=[],
                        error_code="auth_error",
                        error_message="Invalid or expired TAVILY_API_KEY",
                        request_meta=request_meta,
                    )
                if response.status_code >= 500:
                    last_error = httpx.HTTPStatusError(f"Server error: {response.status_code}", request=response.request, response=response)
                    await asyncio.sleep(2**attempt)
                    continue

                response.raise_for_status()
                data = response.json()
                cache_set(cache_k, "tavily", self.BASE_URL, data, ttl_seconds=self.CACHE_TTL)
                candidates = self._parse_results(data, query)
                return self._make_result(
                    status=ConnectorStatus.SUCCESS_WITH_RESULTS if candidates else ConnectorStatus.SUCCESS_EMPTY,
                    candidates=candidates,
                    raw_response=data,
                    request_meta=request_meta,
                )
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(2**attempt)
                continue
            except Exception as exc:
                last_error = exc
                break

        return self._make_result(
            status=ConnectorStatus.FAILED,
            candidates=[],
            error_code="request_failed",
            error_message=str(last_error) if last_error else "Unknown error",
            request_meta=request_meta,
        )

    async def enrich(self, company_ids: list[int], query: EnrichmentQuery) -> ConnectorResult:
        return self._make_result(
            status=ConnectorStatus.UNSUPPORTED,
            candidates=[],
            error_code="unsupported_operation",
            error_message="Tavily Search connector does not support enrichment",
        )


_tavily_connector: Optional[TavilySearchConnector] = None


def get_tavily_connector() -> TavilySearchConnector:
    global _tavily_connector
    if _tavily_connector is None:
        api_key = os.getenv("TAVILY_API_KEY", "").strip()
        _tavily_connector = TavilySearchConnector(api_key=api_key if api_key else None)
    return _tavily_connector

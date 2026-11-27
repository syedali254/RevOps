"""SEC EDGAR connector for public company filings (cleaned, cached, exact matching).

Docs: https://www.sec.gov/edgar/sec-api-documentation
Free official US SEC endpoints; requires descriptive User-Agent per SEC fair access policy.
"""

from __future__ import annotations

import asyncio
import json
import os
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


SEC_BASE_URL = "https://data.sec.gov"
SEC_SUBMISSIONS_URL = f"{SEC_BASE_URL}/submissions"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"

_SUFFIX_RE = re.compile(r"\b(inc\.?|llc\.?|ltd\.?|corp\.?|corporation|co\.?|company|holdings|group|plc)\b", re.IGNORECASE)


def _parse_filing_date(date_str: str | None) -> datetime | None:
    if not date_str:
        return None
    try:
        return datetime.fromisoformat(date_str).replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _norm_legal(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _SUFFIX_RE.sub("", name or "")).strip().lower()


class SECEdgarConnector(BaseConnector):
    """SEC EDGAR connector with 24h cached ticker index and exact legal-name matching."""

    CACHE_TTL = 24 * 3600

    def __init__(
        self,
        timeout: float = 15.0,
        max_retries: int = 2,
        user_agent: Optional[str] = None,
    ):
        super().__init__(api_key=None, timeout=timeout)
        self.max_retries = max_retries
        self.user_agent = (
            user_agent
            or os.getenv("SEC_USER_AGENT", "").strip()
            or "B2BLeadEngine/1.0 (research@b2bleadengine.local)"
        )
        self._client: Optional[httpx.AsyncClient] = None
        self._ticker_index: Optional[dict[str, str]] = None

    @property
    def source_type(self) -> str:
        return "sec_edgar"

    @property
    def provider(self) -> str:
        return "sec"

    @property
    def role(self) -> ConnectorRole:
        return ConnectorRole.ENRICHMENT

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout),
                headers={"Accept": "application/json", "User-Agent": self.user_agent},
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _normalize_cik(self, cik: str) -> str:
        digits = re.sub(r"\D", "", str(cik))
        return digits.zfill(10)

    async def _load_ticker_index(self) -> dict[str, str]:
        if self._ticker_index is not None:
            return self._ticker_index

        cache_k = make_cache_key("sec", SEC_TICKERS_URL)
        cached = cache_get(cache_k)
        if cached and isinstance(cached.get("payload"), dict):
            self._ticker_index = cached["payload"]
            return self._ticker_index

        index: dict[str, str] = {}
        try:
            await get_rate_limiter().wait("sec")
            client = await self._get_client()
            resp = await client.get(SEC_TICKERS_URL)
            if resp.status_code == 200:
                data = resp.json()
                for entry in data.values():
                    if isinstance(entry, dict):
                        title_norm = _norm_legal(entry.get("title", ""))
                        cik = self._normalize_cik(str(entry.get("cik_str", "")))
                        if title_norm and cik:
                            index[title_norm] = cik
                cache_set(cache_k, "sec", SEC_TICKERS_URL, index, ttl_seconds=self.CACHE_TTL)
        except Exception:
            pass
        self._ticker_index = index
        return index

    async def _get_company_cik(self, company_name: str, domain: Optional[str]) -> Optional[str]:
        target = _norm_legal(company_name)
        if not target or len(target) < 3:
            return None
        index = await self._load_ticker_index()
        return index.get(target)

    async def _get_filings(self, cik: str) -> list[dict[str, Any]]:
        normalized_cik = self._normalize_cik(cik)
        url = f"{SEC_SUBMISSIONS_URL}/CIK{normalized_cik}.json"
        cache_k = make_cache_key("sec_filings", url)
        cached = cache_get(cache_k)
        if cached and isinstance(cached.get("payload"), list):
            return cached["payload"]

        for attempt in range(self.max_retries + 1):
            try:
                await get_rate_limiter().wait("sec")
                client = await self._get_client()
                response = await client.get(url)
                if response.status_code == 404:
                    return []
                if response.status_code in (429, 500, 502, 503):
                    await asyncio.sleep(2**attempt)
                    continue
                response.raise_for_status()
                data = response.json()
                filings_data = data.get("filings", {}).get("recent", {})
                acc_nums = filings_data.get("accessionNumber", [])
                filings: list[dict[str, Any]] = []
                for i in range(min(len(acc_nums), 10)):
                    filings.append({
                        "accession_number": acc_nums[i],
                        "filing_date": filings_data["filingDate"][i],
                        "report_date": filings_data.get("reportDate", [None] * len(acc_nums))[i],
                        "form": filings_data["form"][i],
                        "primary_document": filings_data.get("primaryDocument", [None] * len(acc_nums))[i],
                        "primary_doc_description": filings_data.get("primaryDocDescription", [None] * len(acc_nums))[i],
                    })
                cache_set(cache_k, "sec", url, filings, ttl_seconds=self.CACHE_TTL)
                return filings
            except Exception:
                if attempt < self.max_retries:
                    await asyncio.sleep(2**attempt)
        return []

    async def enrich(self, company_ids: list[int], query: EnrichmentQuery) -> ConnectorResult:
        from ..db import session_scope
        from ..models import Company, SourceRecord

        if not company_ids:
            return self._make_result(status=ConnectorStatus.SUCCESS_EMPTY)

        with session_scope() as db:
            companies = db.query(Company).filter(Company.id.in_(company_ids)).all()
            targets = [(c.id, c.canonical_name, normalize_domain(c.website_domain)) for c in companies]

        enriched_count = 0
        for cid, name, domain in targets:
            if domain and domain.endswith(".example.com"):
                with session_scope() as db:
                    db.add(SourceRecord(
                        company_id=cid,
                        source_type="enrichment",
                        provider="sec",
                        source_url=None,
                        retrieved_at=datetime.now(timezone.utc),
                        status="unsupported",
                        error_message="Test fixture domain — skipped SEC lookup",
                    ))
                continue

            cik = await self._get_company_cik(name, domain)
            if not cik:
                with session_scope() as db:
                    db.add(SourceRecord(
                        company_id=cid,
                        source_type="enrichment",
                        provider="sec",
                        source_url=None,
                        retrieved_at=datetime.now(timezone.utc),
                        status="unsupported",
                        error_message="Private company (no exact SEC EDGAR public filer match)",
                    ))
                continue

            filings = await self._get_filings(cik)
            if filings:
                enriched_count += 1
                with session_scope() as db:
                    for filing in filings[:5]:
                        doc = filing.get("primary_document") or ""
                        src_url = (
                            f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{filing['accession_number'].replace('-', '')}/{doc}"
                            if doc
                            else f"{SEC_SUBMISSIONS_URL}/CIK{cik}.json"
                        )
                        db.add(SourceRecord(
                            company_id=cid,
                            source_type="enrichment",
                            provider="sec",
                            source_url=src_url,
                            retrieved_at=datetime.now(timezone.utc),
                            published_at=_parse_filing_date(filing.get("filing_date")),
                            status="success_with_results",
                            raw_payload_json=json.dumps({**filing, "cik": cik}),
                        ))
            else:
                with session_scope() as db:
                    db.add(SourceRecord(
                        company_id=cid,
                        source_type="enrichment",
                        provider="sec",
                        source_url=f"{SEC_SUBMISSIONS_URL}/CIK{cik}.json",
                        retrieved_at=datetime.now(timezone.utc),
                        status="success_empty",
                        error_message="No recent SEC filings found",
                    ))

        return self._make_result(
            status=ConnectorStatus.SUCCESS_WITH_RESULTS if enriched_count > 0 else ConnectorStatus.SUCCESS_EMPTY,
            request_meta={"company_ids": company_ids, "enriched": enriched_count},
        )

    async def discover(self, query: DiscoveryQuery) -> ConnectorResult:
        return self._make_result(
            status=ConnectorStatus.UNSUPPORTED,
            error_code="unsupported_operation",
            error_message="SEC EDGAR connector does not support broad discovery",
        )


_sec_connector: Optional[SECEdgarConnector] = None


def get_sec_connector() -> SECEdgarConnector:
    global _sec_connector
    if _sec_connector is None:
        _sec_connector = SECEdgarConnector()
    return _sec_connector

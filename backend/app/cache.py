"""SQLite TTL HTTP cache and per-provider async token-bucket rate limiter.

Protects free-tier API quotas (Tavily, Exa, GNews, GLEIF, SEC, Wikidata, Groq)
and keeps repeat demo runs fast and deterministic while preserving real timestamps.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from .db import session_scope
from .models import HttpCache, utcnow


def make_cache_key(provider: str, url: str, params: Any = None) -> str:
    raw = json.dumps({"provider": provider, "url": url, "params": params}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def cache_get(cache_key: str) -> Optional[dict[str, Any]]:
    """Return cached dict if present and unexpired, else None."""
    now = utcnow()
    try:
        with session_scope() as db:
            row = db.get(HttpCache, cache_key)
            if row is None:
                return None
            exp = row.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp <= now:
                db.delete(row)
                return None
            return {
                "status_code": row.status_code,
                "payload": json.loads(row.payload_json),
                "fetched_at": row.fetched_at,
                "url": row.url,
                "cached": True,
            }
    except Exception:
        return None


def cache_set(
    cache_key: str,
    provider: str,
    url: str,
    payload: Any,
    ttl_seconds: int = 3600,
    status_code: int = 200,
) -> None:
    """Upsert a cache row in SQLite."""
    now = utcnow()
    expires_at = now + timedelta(seconds=ttl_seconds)
    encoded = json.dumps(payload, default=str, ensure_ascii=False)
    try:
        with session_scope() as db:
            row = db.get(HttpCache, cache_key)
            if row is None:
                db.add(
                    HttpCache(
                        cache_key=cache_key,
                        provider=provider,
                        url=url[:1000],
                        status_code=status_code,
                        payload_json=encoded,
                        fetched_at=now,
                        expires_at=expires_at,
                    )
                )
            else:
                row.status_code = status_code
                row.payload_json = encoded
                row.fetched_at = now
                row.expires_at = expires_at
    except Exception:
        pass


def cache_stats() -> dict[str, Any]:
    """Return count of active cache entries by provider."""
    now = utcnow()
    try:
        with session_scope() as db:
            rows = db.query(HttpCache).all()
            by_provider: dict[str, int] = {}
            active = 0
            for r in rows:
                exp = r.expires_at
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=timezone.utc)
                if exp > now:
                    active += 1
                    by_provider[r.provider] = by_provider.get(r.provider, 0) + 1
            return {"active_entries": active, "by_provider": by_provider}
    except Exception:
        return {"active_entries": 0, "by_provider": {}}


class AsyncRateLimiter:
    """Lightweight per-provider min-interval rate limiter."""

    def __init__(self) -> None:
        self._last_call: dict[str, float] = {}
        self._min_intervals: dict[str, float] = {
            "gleif": 1.1,        # 60 req/min max
            "sec": 0.15,         # 10 req/sec max
            "wikidata": 1.0,     # polite WDQS spacing
            "rdap": 0.5,         # polite rdap.org spacing
            "google_news": 0.6,  # polite RSS spacing
            "groq": 0.4,         # ~30 RPM + TPM spacing
            "tavily": 0.3,
            "exa": 0.3,
            "ats": 0.25,
        }

    async def wait(self, provider: str) -> None:
        interval = self._min_intervals.get(provider, 0.1)
        now = time.monotonic()
        last = self._last_call.get(provider, 0.0)
        elapsed = now - last
        if elapsed < interval:
            await asyncio.sleep(interval - elapsed)
        self._last_call[provider] = time.monotonic()


_rate_limiter = AsyncRateLimiter()


def get_rate_limiter() -> AsyncRateLimiter:
    return _rate_limiter

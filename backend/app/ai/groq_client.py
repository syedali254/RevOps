"""Token-aware Multi-Model Groq API client with SQLite caching, failover, and usage logging.

Groq's free tier enforces isolated per-model rate limits (typically 30 RPM, 1,000 RPD,
and 8,000 TPM per model). This client:
1. Caches prompt completions in SQLite `http_cache` by content hash (0 tokens on repeat runs).
2. Rotates cleanly across isolated free-tier model buckets on 429/413/model errors.
3. Strips markdown JSON fences before Pydantic validation.
4. Persists real token, latency, and cost telemetry to the `ai_usage` table.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Optional, Type, TypeVar

from groq import AsyncGroq
from pydantic import BaseModel, ValidationError

from ..cache import cache_get, cache_set, get_rate_limiter
from ..db import session_scope
from ..models import AiUsageLog

T = TypeVar("T", bound="BaseModel")


@dataclass
class GroqUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: int = 0


@dataclass
class GroqResponse:
    content: str
    usage: GroqUsage
    model: str
    finish_reason: str
    cached: bool = False


# Estimated production pricing ($ per 1M tokens) for ROI projection — Free tier costs $0.00
GROQ_PRICING = {
    "openai/gpt-oss-120b": {"input": 0.15, "output": 0.60},
    "openai/gpt-oss-20b": {"input": 0.08, "output": 0.30},
    "qwen/qwen3.8-27b": {"input": 0.25, "output": 0.55},
    "qwen/qwen3-32b": {"input": 0.29, "output": 0.59},
    "llama-3.3-70b-versatile": {"input": 0.59, "output": 0.79},
    "llama-3.1-8b-instant": {"input": 0.05, "output": 0.08},
}

# Isolated free-tier model buckets by workload tier
MODEL_POOLS: dict[str, list[str]] = {
    "reasoning": [
        "openai/gpt-oss-120b",
        "qwen/qwen3.8-27b",
        "openai/gpt-oss-20b",
        "llama-3.3-70b-versatile",
    ],
    "fast": [
        "openai/gpt-oss-20b",
        "qwen/qwen3.8-27b",
        "openai/gpt-oss-120b",
        "llama-3.1-8b-instant",
    ],
}

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)
_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _extract_json_text(raw: str) -> str:
    text = _THINK_TAG_RE.sub("", (raw or "")).strip()
    m = _CODE_FENCE_RE.match(text)
    if m:
        text = m.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return text[start : end + 1]
    return text


class GroqService:
    """Async multi-model Groq client with SQLite cache, failover, and usage logging."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        temperature: float = 0.15,
        max_tokens: int = 2400,
        max_retries: int = 2,
        cache_ttl: int = 24 * 3600,
    ):
        self.api_key = (api_key or os.getenv("GROQ_API_KEY", "")).strip()
        self.model = model or os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip() or "openai/gpt-oss-120b"
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.max_retries = max_retries
        self.cache_ttl = cache_ttl

        if not self.api_key:
            raise ValueError("GROQ_API_KEY not configured")

        self._usage_log: list[dict[str, Any]] = []
        self._unavailable_models: set[str] = set()

    def _pool_for(self, tier: Literal["reasoning", "fast"]) -> list[str]:
        pool = list(MODEL_POOLS.get(tier, MODEL_POOLS["reasoning"]))
        if tier == "reasoning" and self.model and self.model not in pool:
            pool.insert(0, self.model)
        elif tier == "reasoning" and self.model in pool:
            pool.remove(self.model)
            pool.insert(0, self.model)
        available = [m for m in pool if m not in self._unavailable_models]
        return available or pool

    def _cache_key(self, tier: str, messages: list[dict[str, Any]], max_tokens: int) -> str:
        key_data = {"tier": tier, "messages": messages, "max_tokens": max_tokens}
        return "groq:" + hashlib.sha256(json.dumps(key_data, sort_keys=True).encode()).hexdigest()

    def _calculate_cost(self, model: str, usage: GroqUsage) -> float:
        pricing = GROQ_PRICING.get(model, {"input": 0.15, "output": 0.60})
        return (usage.prompt_tokens / 1_000_000) * pricing["input"] + (
            usage.completion_tokens / 1_000_000
        ) * pricing["output"]

    def _persist_usage(
        self,
        *,
        operation: str,
        model: str,
        usage: GroqUsage,
        latency_ms: int,
        success: bool,
        cached: bool = False,
        company_id: Optional[int] = None,
        error: Optional[str] = None,
    ) -> None:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "operation": operation,
            "model": model,
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "total_tokens": usage.total_tokens,
            "estimated_cost_usd": usage.estimated_cost_usd,
            "latency_ms": latency_ms,
            "cached": cached,
            "success": success,
            "error": error,
        }
        self._usage_log.append(entry)
        try:
            with session_scope() as db:
                db.add(
                    AiUsageLog(
                        company_id=company_id,
                        provider="groq",
                        model_name=model,
                        operation_type=operation,
                        prompt_tokens=usage.prompt_tokens,
                        completion_tokens=usage.completion_tokens,
                        total_tokens=usage.total_tokens,
                        estimated_cost_usd=usage.estimated_cost_usd,
                        latency_ms=latency_ms,
                        cached=cached,
                        success=success,
                        error_message=error[:500] if error else None,
                    )
                )
        except Exception:
            pass

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        tier: Literal["reasoning", "fast"] = "reasoning",
        operation: str = "completion",
        company_id: Optional[int] = None,
        use_cache: bool = True,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        json_mode: bool = False,
    ) -> GroqResponse:
        tok_limit = max_tokens or self.max_tokens
        temp = self.temperature if temperature is None else temperature
        cache_k = self._cache_key(tier, messages, tok_limit)

        if use_cache:
            cached = cache_get(cache_k)
            if cached and isinstance(cached.get("payload"), dict):
                p = cached["payload"]
                usage = GroqUsage(
                    prompt_tokens=int(p.get("prompt_tokens", 0)),
                    completion_tokens=int(p.get("completion_tokens", 0)),
                    total_tokens=int(p.get("total_tokens", 0)),
                    estimated_cost_usd=0.0,
                    latency_ms=0,
                )
                self._persist_usage(
                    operation=operation,
                    model=p.get("model", self.model),
                    usage=usage,
                    latency_ms=0,
                    success=True,
                    cached=True,
                    company_id=company_id,
                )
                return GroqResponse(
                    content=p.get("content", ""),
                    usage=usage,
                    model=p.get("model", self.model),
                    finish_reason=p.get("finish_reason", "stop"),
                    cached=True,
                )

        last_error: Optional[Exception] = None
        candidates = self._pool_for(tier)

        # Fresh AsyncGroq per event loop so asyncio.run() calls in sync LangGraph nodes never fail with closed loop
        async with AsyncGroq(api_key=self.api_key) as client:
            for model_id in candidates:
                use_json_format = json_mode
                for attempt in range(2):
                    start_ts = time.time()
                    try:
                        await get_rate_limiter().wait("groq")
                        is_reasoning_model = model_id.startswith("openai/gpt-oss") or "qwen3" in model_id
                        effective_max_tokens = max(tok_limit, 2800) if (is_reasoning_model and json_mode) else tok_limit
                        kwargs: dict[str, Any] = {
                            "model": model_id,
                            "messages": messages,
                            "temperature": temp,
                            "max_tokens": effective_max_tokens,
                        }
                        if model_id.startswith("openai/gpt-oss"):
                            kwargs["reasoning_effort"] = "low"
                        if use_json_format:
                            kwargs["response_format"] = {"type": "json_object"}
                        resp = await client.chat.completions.create(**kwargs)
                        latency_ms = int((time.time() - start_ts) * 1000)
                        u = resp.usage
                        usage = GroqUsage(
                            prompt_tokens=u.prompt_tokens if u else 0,
                            completion_tokens=u.completion_tokens if u else 0,
                            total_tokens=u.total_tokens if u else 0,
                            latency_ms=latency_ms,
                        )
                        usage.estimated_cost_usd = self._calculate_cost(model_id, usage)
                        content = (resp.choices[0].message.content or "").strip()
                        finish_reason = resp.choices[0].finish_reason or "stop"

                        if use_cache and content:
                            cache_set(
                                cache_k,
                                "groq",
                                f"groq://{model_id}/{operation}",
                                {
                                    "content": content,
                                    "model": resp.model or model_id,
                                    "finish_reason": finish_reason,
                                    "prompt_tokens": usage.prompt_tokens,
                                    "completion_tokens": usage.completion_tokens,
                                    "total_tokens": usage.total_tokens,
                                },
                                ttl_seconds=self.cache_ttl,
                            )
                        self._persist_usage(
                            operation=operation,
                            model=resp.model or model_id,
                            usage=usage,
                            latency_ms=latency_ms,
                            success=True,
                            cached=False,
                            company_id=company_id,
                        )
                        return GroqResponse(
                            content=content,
                            usage=usage,
                            model=resp.model or model_id,
                            finish_reason=finish_reason,
                            cached=False,
                        )
                    except Exception as exc:
                        last_error = exc
                        err_str = str(exc)
                        latency_ms = int((time.time() - start_ts) * 1000)
                        self._persist_usage(
                            operation=operation,
                            model=model_id,
                            usage=GroqUsage(latency_ms=latency_ms),
                            latency_ms=latency_ms,
                            success=False,
                            company_id=company_id,
                            error=err_str,
                        )
                        if "model_not_found" in err_str or "does not exist" in err_str:
                            self._unavailable_models.add(model_id)
                            break
                        if use_json_format and attempt == 0 and "json_validate_failed" in err_str:
                            # Retry once without strict server-side JSON validator; our parser strips fences/think tags
                            use_json_format = False
                            await asyncio.sleep(0.2)
                            continue
                        # Rotate immediately to the next isolated model bucket on 429/413/400
                        await asyncio.sleep(0.3)
                        break

        raise last_error or RuntimeError("All Groq model buckets failed")

    async def structured_completion(
        self,
        messages: list[dict[str, Any]],
        response_model: Type[T],
        *,
        tier: Literal["reasoning", "fast"] = "reasoning",
        operation: str = "structured",
        company_id: Optional[int] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        use_cache: bool = True,
    ) -> tuple[T, GroqResponse]:
        """Execute completion with strict JSON fence stripping & Pydantic validation."""
        schema = response_model.model_json_schema()
        messages_with_schema = messages + [
            {
                "role": "system",
                "content": (
                    "Return ONLY a single valid JSON object matching this JSON schema "
                    "(no markdown fences, no commentary):\n"
                    f"{json.dumps(schema)}"
                ),
            }
        ]

        resp = await self.complete(
            messages_with_schema,
            tier=tier,
            operation=operation,
            company_id=company_id,
            temperature=temperature,
            max_tokens=max_tokens,
            use_cache=use_cache,
            json_mode=True,
        )

        try:
            parsed = json.loads(_extract_json_text(resp.content))
            return response_model.model_validate(parsed), resp
        except (json.JSONDecodeError, ValidationError) as err:
            correction = messages_with_schema + [
                {"role": "assistant", "content": resp.content[:1500]},
                {
                    "role": "user",
                    "content": f"Fix JSON validation error ({err}) and output ONLY valid JSON.",
                },
            ]
            resp2 = await self.complete(
                correction,
                tier=tier,
                operation=f"{operation}_retry",
                company_id=company_id,
                temperature=0.0,
                max_tokens=max_tokens,
                use_cache=False,
                json_mode=True,
            )
            parsed2 = json.loads(_extract_json_text(resp2.content))
            return response_model.model_validate(parsed2), resp2

    def get_usage_stats(self) -> dict[str, Any]:
        total_tokens = sum(u["total_tokens"] for u in self._usage_log)
        total_cost = sum(u["estimated_cost_usd"] for u in self._usage_log)
        successful = sum(1 for u in self._usage_log if u["success"])
        return {
            "total_calls": len(self._usage_log),
            "successful_calls": successful,
            "failed_calls": len(self._usage_log) - successful,
            "total_tokens": total_tokens,
            "total_estimated_cost_usd": round(total_cost, 6),
        }


_groq_service: Optional[GroqService] = None


def get_groq_service(
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    temperature: float = 0.15,
    max_tokens: int = 2400,
) -> GroqService:
    global _groq_service
    env_key = (api_key or os.getenv("GROQ_API_KEY", "")).strip()
    if _groq_service is None or _groq_service.api_key != env_key:
        _groq_service = GroqService(
            api_key=env_key,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
    return _groq_service


def reset_groq_service() -> None:
    global _groq_service
    _groq_service = None

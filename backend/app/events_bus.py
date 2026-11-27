"""In-process real-time SSE event bus (zero Redis / external broker required).

Publishes structured workflow progress events to live browser subscribers while
durable history remains persisted in SQLite `stage_events`.
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any


class LiveEventBus:
    def __init__(self) -> None:
        self._run_subscribers: dict[int, set[asyncio.Queue[str]]] = defaultdict(set)
        self._campaign_subscribers: dict[int, set[asyncio.Queue[str]]] = defaultdict(set)
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe_run(self, run_id: int) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=200)
        self._run_subscribers[run_id].add(q)
        return q

    def unsubscribe_run(self, run_id: int, q: asyncio.Queue[str]) -> None:
        self._run_subscribers[run_id].discard(q)
        if not self._run_subscribers[run_id]:
            self._run_subscribers.pop(run_id, None)

    def subscribe_campaign(self, campaign_id: int) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=200)
        self._campaign_subscribers[campaign_id].add(q)
        return q

    def unsubscribe_campaign(self, campaign_id: int, q: asyncio.Queue[str]) -> None:
        self._campaign_subscribers[campaign_id].discard(q)
        if not self._campaign_subscribers[campaign_id]:
            self._campaign_subscribers.pop(campaign_id, None)

    def _enqueue(self, queues: set[asyncio.Queue[str]], payload: str) -> None:
        for q in list(queues):
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    pass

    def publish(
        self,
        event_type: str,
        data: dict[str, Any],
        *,
        run_id: int | None = None,
        campaign_id: int | None = None,
    ) -> None:
        envelope = {
            "type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **data,
        }
        encoded = json.dumps(envelope, default=str, ensure_ascii=False)

        def _dispatch() -> None:
            if run_id is not None and run_id in self._run_subscribers:
                self._enqueue(self._run_subscribers[run_id], encoded)
            if campaign_id is not None and campaign_id in self._campaign_subscribers:
                self._enqueue(self._campaign_subscribers[campaign_id], encoded)

        try:
            running = asyncio.get_running_loop()
            running.call_soon_threadsafe(_dispatch)
        except RuntimeError:
            if self._loop and self._loop.is_running():
                self._loop.call_soon_threadsafe(_dispatch)
            else:
                _dispatch()


_bus = LiveEventBus()


def get_event_bus() -> LiveEventBus:
    return _bus

"""Lightweight in-memory SSE pub/sub bus for live Admin Dashboard updates."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi.sse import ServerSentEvent


class AdminEventBus:
    """Broadcasts live typed SSE events to all connected authorized admin sessions."""

    def __init__(self, max_queue_size: int = 128) -> None:
        self._max_queue_size = max_queue_size
        self._subscribers: set[asyncio.Queue[ServerSentEvent]] = set()
        self._last_event_ts: dict[str, float] = {}

    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def publish(
        self,
        event: str,
        payload: dict[str, Any] | None = None,
        *,
        min_interval_seconds: float = 0.0,
    ) -> None:
        """Non-blocking publish with optional per-event coalescing/debounce."""
        if not self._subscribers:
            return
        if min_interval_seconds > 0:
            now = time.monotonic()
            prev = self._last_event_ts.get(event, 0.0)
            if now - prev < min_interval_seconds:
                return
            self._last_event_ts[event] = now

        sse = ServerSentEvent(event=event, data=payload or {"ok": True})
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(sse)
            except asyncio.QueueFull:
                pass

    async def subscribe(
        self,
        *,
        keepalive_seconds: float | None = 15.0,
    ) -> AsyncIterator[ServerSentEvent]:
        """Yield live admin SSE events with periodic keepalive comments."""
        queue: asyncio.Queue[ServerSentEvent] = asyncio.Queue(maxsize=self._max_queue_size)
        self._subscribers.add(queue)
        try:
            yield ServerSentEvent(event="connected", data={"subscribers": len(self._subscribers)})
            while True:
                try:
                    if keepalive_seconds is not None:
                        yield await asyncio.wait_for(queue.get(), timeout=keepalive_seconds)
                    else:
                        yield await queue.get()
                except TimeoutError:
                    yield ServerSentEvent(comment="keepalive")
        finally:
            self._subscribers.discard(queue)


_ADMIN_BUS = AdminEventBus()


def get_admin_event_bus() -> AdminEventBus:
    """Return process-wide AdminEventBus singleton."""
    return _ADMIN_BUS


def publish_admin_event(
    event: str,
    payload: dict[str, Any] | None = None,
    *,
    min_interval_seconds: float = 0.0,
) -> None:
    """Convenience helper to broadcast an admin dashboard update event."""
    _ADMIN_BUS.publish(event, payload, min_interval_seconds=min_interval_seconds)

"""Per-session pub/sub SSE event bus for cross-device live sync."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator

from fastapi.sse import ServerSentEvent


class SessionEventBus:
    """Broadcasts live SSE events to all subscribed devices for a session."""

    def __init__(self, max_queue_size: int = 256) -> None:
        self._max_queue_size = max_queue_size
        self._subscribers: dict[str, set[asyncio.Queue[ServerSentEvent]]] = defaultdict(set)

    def subscriber_count(self, session_id: str) -> int:
        """Return number of active subscribers for session_id."""
        return len(self._subscribers.get(session_id, ()))

    def publish(self, session_id: str, event: ServerSentEvent) -> None:
        """Publish an SSE event to all active subscribers without blocking."""
        for queue in list(self._subscribers.get(session_id, ())):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    async def subscribe(
        self,
        session_id: str,
        *,
        keepalive_seconds: float | None = 15.0,
    ) -> AsyncIterator[ServerSentEvent]:
        """Yield live SSE events (with periodic keepalive comments) until unsubscribed."""
        queue: asyncio.Queue[ServerSentEvent] = asyncio.Queue(maxsize=self._max_queue_size)
        self._subscribers[session_id].add(queue)
        try:
            while True:
                try:
                    if keepalive_seconds is not None:
                        yield await asyncio.wait_for(queue.get(), timeout=keepalive_seconds)
                    else:
                        yield await queue.get()
                except TimeoutError:
                    yield ServerSentEvent(comment="keepalive")
        finally:
            subs = self._subscribers.get(session_id)
            if subs is not None:
                subs.discard(queue)
                if not subs:
                    self._subscribers.pop(session_id, None)

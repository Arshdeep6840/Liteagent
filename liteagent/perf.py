"""Lightweight in-memory TTL cache and fast-path greeting classifier for LiteAgent."""

from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from typing import Generic, TypeVar

T = TypeVar("T")

_GREETING_RE = re.compile(
    r"^\s*(hi|hello|hey|yo|sup|good\s+(morning|afternoon|evening)|"
    r"thanks|thank\s+you|thx|ok|okay|cool|great|bye|goodbye|how\s+are\s+you)"
    r"[!?. ,]*$",
    re.IGNORECASE,
)


def is_trivial_greeting(prompt: str) -> bool:
    """Return True for pure short greetings/acks that do not need 40+ tool schemas."""
    cleaned = prompt.strip()
    return 0 < len(cleaned) <= 40 and bool(_GREETING_RE.match(cleaned))


class TTLCache(Generic[T]):
    """Bounded, thread-safe in-memory TTL cache with hit/miss telemetry."""

    def __init__(self, *, ttl_seconds: float = 5.0, max_items: int = 256) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_items = max_items
        self._lock = threading.Lock()
        self._data: OrderedDict[str, tuple[float, T]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> tuple[bool, T | None]:
        """Look up key; returns (found, value)."""
        now = time.monotonic()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                self.misses += 1
                return False, None
            expires_at, value = entry
            if now >= expires_at:
                self._data.pop(key, None)
                self.misses += 1
                return False, None
            self._data.move_to_end(key)
            self.hits += 1
            return True, value

    def set(self, key: str, value: T, ttl_seconds: float | None = None) -> None:
        """Store value with monotonic expiration and LRU eviction."""
        ttl = self.ttl_seconds if ttl_seconds is None else ttl_seconds
        expires_at = time.monotonic() + max(0.0, ttl)
        with self._lock:
            self._data[key] = (expires_at, value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_items:
                self._data.popitem(last=False)

    def clear(self) -> None:
        """Invalidate all cached entries."""
        with self._lock:
            self._data.clear()

    def stats(self) -> dict[str, float | int]:
        """Return lightweight hit/miss statistics."""
        with self._lock:
            total = self.hits + self.misses
            return {
                "hits": self.hits,
                "misses": self.misses,
                "entries": len(self._data),
                "hit_rate": round(self.hits / total, 4) if total else 0.0,
            }

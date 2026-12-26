"""Unit tests for LiteAgent TTL cache and fast-path greeting detector."""

from __future__ import annotations

import time

from liteagent.perf import TTLCache, is_trivial_greeting


def test_ttl_cache_hit_miss_eviction_and_expiry() -> None:
    cache: TTLCache[int] = TTLCache(ttl_seconds=0.08, max_items=2)
    assert cache.get("a") == (False, None)
    cache.set("a", 1)
    assert cache.get("a") == (True, 1)
    cache.set("b", 2)
    cache.set("c", 3)  # evicts LRU "a"
    assert cache.get("a") == (False, None)
    assert cache.get("b") == (True, 2)
    time.sleep(0.1)
    assert cache.get("b") == (False, None)
    stats = cache.stats()
    assert stats["hits"] == 2
    assert stats["misses"] == 3


def test_is_trivial_greeting_skips_tools_only_for_pure_greetings() -> None:
    assert is_trivial_greeting("hi") is True
    assert is_trivial_greeting("Hello!") is True
    assert is_trivial_greeting("thanks a lot") is False
    assert is_trivial_greeting("Thanks!") is True
    assert is_trivial_greeting("list files in my workspace") is False
    assert is_trivial_greeting("hi open chrome and search AI") is False

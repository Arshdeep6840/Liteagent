"""Protected /api/v1/metrics endpoint returning 7-day observability & RSS telemetry."""

from __future__ import annotations

import os
from typing import Any

import psutil
from fastapi import APIRouter, Depends, Request

from liteagent.api.health import _LLM_PROBE_CACHE
from liteagent.perf import TTLCache
from liteagent.security import verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["metrics"],
    dependencies=[Depends(verify_bearer_token)],
)

_PEAK_RSS_MB = 0.0
_METRICS_CACHE: TTLCache[dict[str, Any]] = TTLCache(ttl_seconds=5.0, max_items=4)


@router.get("/metrics")
async def get_metrics(request: Request) -> dict[str, Any]:
    """Return cached 7-day run metrics, active/peak RSS, job count, and cache stats."""
    global _PEAK_RSS_MB
    found, cached = _METRICS_CACHE.get("summary_7d")
    if found and cached is not None:
        base = cached
    else:
        summary = await request.app.state.db.get_metrics_summary(days=7)
        jobs = await request.app.state.db.list_scheduled_jobs()
        base = {**summary, "scheduled_jobs_count": len(jobs)}
        _METRICS_CACHE.set("summary_7d", base)

    rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
    _PEAK_RSS_MB = max(_PEAK_RSS_MB, rss_mb)
    memory_store = getattr(request.app.state, "memory_store", None)
    mem_cache_stats = memory_store._embed_cache.stats() if memory_store is not None else {}
    return {
        **base,
        "rss_mb": rss_mb,
        "peak_rss_mb": _PEAK_RSS_MB,
        "cache_stats": {
            "health_llm": _LLM_PROBE_CACHE.stats(),
            "metrics_summary": _METRICS_CACHE.stats(),
            "memory_embed": mem_cache_stats,
        },
    }

"""Protected /api/v1/metrics endpoint returning 7-day observability & RSS telemetry."""

from __future__ import annotations

import os
from typing import Any

import psutil
from fastapi import APIRouter, Depends, Request

from liteagent.security import verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["metrics"],
    dependencies=[Depends(verify_bearer_token)],
)

_PEAK_RSS_MB = 0.0


@router.get("/metrics")
async def get_metrics(request: Request) -> dict[str, Any]:
    """Return 7-day aggregated run metrics, active/peak RSS memory, and job count."""
    global _PEAK_RSS_MB
    summary = await request.app.state.db.get_metrics_summary(days=7)
    jobs = await request.app.state.db.list_scheduled_jobs()
    rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
    _PEAK_RSS_MB = max(_PEAK_RSS_MB, rss_mb)
    return {
        **summary,
        "rss_mb": rss_mb,
        "peak_rss_mb": _PEAK_RSS_MB,
        "scheduled_jobs_count": len(jobs),
    }

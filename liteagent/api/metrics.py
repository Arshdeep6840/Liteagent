"""Protected /api/v1/metrics endpoint."""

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


@router.get("/metrics")
async def get_metrics(request: Request) -> dict[str, Any]:
    """Return aggregate run metrics, active RSS memory, and scheduled job count."""
    summary = await request.app.state.db.get_metrics_summary()
    jobs = await request.app.state.db.list_scheduled_jobs()
    rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
    return {
        **summary,
        "rss_mb": rss_mb,
        "scheduled_jobs_count": len(jobs),
    }

"""Public /api/v1/health endpoint."""

from __future__ import annotations

import os

import psutil
from fastapi import APIRouter, Request

from liteagent import __version__
from liteagent.schemas import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/api/v1/health", response_model=HealthResponse)
async def health_check(request: Request) -> HealthResponse:
    """Return Hub liveness, RSS memory, SQLite WAL status, and MCP server count."""
    rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
    mcp_client = request.app.state.mcp_client
    journal_mode = getattr(request.app.state, "journal_mode", "unknown")
    statuses = mcp_client.server_statuses()
    active = mcp_client.active_server_count()
    return HealthResponse(
        status="ok" if journal_mode == "wal" else "degraded",
        version=__version__,
        rss_mb=rss_mb,
        journal_mode=journal_mode,
        active_mcp_servers=active,
        mcp_servers=statuses,
    )

"""Public /api/v1/health endpoint."""

from __future__ import annotations

import os
from typing import Annotated

import httpx
import psutil
from fastapi import APIRouter, Depends, Request

from liteagent import __version__
from liteagent.config import Settings, get_settings
from liteagent.schemas import HealthResponse

router = APIRouter(tags=["health"])


async def _probe_llm(base_url: str) -> bool:
    """Check whether the local OpenAI-compatible LLM endpoint responds within 1.5s."""
    probe_url = f"{base_url.rstrip('/')}/models"
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            resp = await client.get(probe_url)
            return resp.status_code < 500
    except (httpx.HTTPError, OSError):
        return False


@router.get("/api/v1/health", response_model=HealthResponse)
async def health_check(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    """Return Hub liveness, LLM reachability, RSS memory, WAL status, and MCP count."""
    rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
    llm_reachable = await _probe_llm(settings.llm_base_url)

    mcp_client = getattr(request.app.state, "mcp_client", None)
    db = getattr(request.app.state, "db", None)
    journal_mode = getattr(request.app.state, "journal_mode", "unknown")
    schema_version = await db.get_schema_version() if db is not None else 0
    statuses = mcp_client.server_statuses() if mcp_client is not None else {}
    active = mcp_client.active_server_count() if mcp_client is not None else 0

    return HealthResponse(
        status="ok" if journal_mode == "wal" else "degraded",
        active_model=settings.model,
        llm_reachable=llm_reachable,
        rss_mb=rss_mb,
        active_mcp_servers=active,
        schema_version=schema_version,
        version=__version__,
        journal_mode=journal_mode,
        mcp_servers=statuses,
    )

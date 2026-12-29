"""Public /api/v1/health endpoint."""

from __future__ import annotations

import os
from typing import Annotated

import httpx
import psutil
from fastapi import APIRouter, Depends, Request

from liteagent import __version__
from liteagent.config import Settings, get_settings
from liteagent.perf import TTLCache
from liteagent.schemas import HealthResponse

router = APIRouter(tags=["health"])

_LLM_PROBE_CACHE: TTLCache[bool] = TTLCache(ttl_seconds=5.0, max_items=8)


async def _probe_llm(
    base_url: str,
    client: httpx.AsyncClient | None = None,
    headers: dict[str, str] | None = None,
) -> bool:
    """Check OpenAI-compatible LLM reachability with pooled client and 5s TTL cache."""
    probe_url = f"{base_url.rstrip('/')}/models"
    found, cached = _LLM_PROBE_CACHE.get(probe_url)
    if found and cached is not None:
        return cached
    try:
        if client is not None:
            resp = await client.get(probe_url, headers=headers)
            ok = resp.status_code < 500
        else:
            async with httpx.AsyncClient(timeout=1.5) as tmp:
                resp = await tmp.get(probe_url, headers=headers)
                ok = resp.status_code < 500
    except (httpx.HTTPError, OSError):
        ok = False
    _LLM_PROBE_CACHE.set(probe_url, ok)
    return ok


@router.get("/api/v1/health", response_model=HealthResponse)
async def health_check(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    """Return Hub liveness, LLM reachability, RSS memory, WAL status, and MCP count."""
    rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
    http_client = getattr(request.app.state, "http_client", None)
    llm_reachable = await _probe_llm(
        settings.llm_base_url,
        client=http_client,
        headers=settings.llm_auth_headers,
    )

    mcp_client = getattr(request.app.state, "mcp_client", None)
    db = getattr(request.app.state, "db", None)
    journal_mode = getattr(request.app.state, "journal_mode", "unknown")
    cached_schema = getattr(request.app.state, "schema_version", None)
    if cached_schema is not None:
        schema_version = int(cached_schema)
    else:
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

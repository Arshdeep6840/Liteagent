"""RBAC-protected /api/v1/admin/* REST API for the LiteAgent Admin Dashboard."""

from __future__ import annotations

import csv
import io
import os
import secrets
import time
from collections.abc import AsyncIterable
from typing import Any, Literal

import httpx
import psutil
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field

from liteagent import __version__
from liteagent.admin_events import get_admin_event_bus, publish_admin_event
from liteagent.api.health import _LLM_PROBE_CACHE, _probe_llm
from liteagent.api.metrics import _METRICS_CACHE
from liteagent.api.models import invalidate_models_cache
from liteagent.config import Settings, get_settings
from liteagent.control.permissions import is_emergency_stopped
from liteagent.security import (
    decrypt_secret,
    encrypt_secret,
    issue_admin_session,
    provider_auth_headers,
    require_admin,
    revoke_admin_session,
)

# Public admin auth router (login validates .env username/password with constant-time compare).
auth_router = APIRouter(prefix="/api/v1/admin", tags=["admin-auth"])

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)


class AdminLoginRequest(BaseModel):
    """Admin username + password login payload."""

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


@auth_router.post("/login")
async def admin_login(body: AdminLoginRequest, request: Request) -> dict[str, Any]:
    """Authenticate admin using LITEAGENT_ADMIN_USERNAME and LITEAGENT_ADMIN_PASSWORD."""
    settings: Settings = (
        request.app.state.settings
        if hasattr(request.app.state, "settings")
        else get_settings()
    )
    if settings.admin_password is None or not settings.admin_password.get_secret_value().strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin password is not configured in .env (LITEAGENT_ADMIN_PASSWORD).",
        )
    expected_user = settings.admin_username.strip()
    expected_pass = settings.admin_password.get_secret_value().strip()
    user_ok = secrets.compare_digest(body.username.strip(), expected_user)
    pass_ok = secrets.compare_digest(body.password, expected_pass)
    if not (user_ok and pass_ok):
        await request.app.state.db.log_admin_audit(
            admin_id=body.username.strip()[:64] or "unknown",
            action="admin.login",
            resource_type="admin_session",
            result="denied",
            request_id=request.headers.get("X-Request-ID", ""),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin username or password.",
        )
    session_token, expires_at = issue_admin_session(expected_user)
    await request.app.state.db.log_admin_audit(
        admin_id=expected_user,
        action="admin.login",
        resource_type="admin_session",
        result="ok",
        request_id=request.headers.get("X-Request-ID", ""),
    )
    return {
        "access_token": session_token,
        "token_type": "bearer",
        "username": expected_user,
        "role": "super_admin",
        "expires_at": expires_at,
    }


@router.post("/logout")
async def admin_logout(request: Request) -> dict[str, Any]:
    """Invalidate the caller's admin session token."""
    auth_header = request.headers.get("Authorization", "")
    raw = auth_header.split(" ", 1)[1].strip() if auth_header.lower().startswith("bearer ") else ""
    revoked = revoke_admin_session(raw) if raw else False
    return {"logged_out": True, "revoked": revoked}

ROLE_PERMISSIONS: dict[str, list[str]] = {
    "super_admin": [
        "view",
        "create",
        "update",
        "delete",
        "manage_credentials",
        "manage_users",
        "manage_system_config",
    ],
    "admin": [
        "view",
        "create",
        "update",
        "delete",
        "manage_users",
        "manage_system_config",
    ],
    "support": ["view"],
    "user": [],
}


def _mask_secret(raw: str | None) -> str:
    if not raw or not raw.strip():
        return ""
    s = raw.strip()
    if len(s) <= 4:
        return "****"
    return f"****...{s[-4:]}"


def _csv_safe(val: object) -> str:
    s = str(val if val is not None else "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _req_id(request: Request) -> str:
    return request.headers.get("X-Request-ID", "")


def _admin_actor(request: Request) -> str:
    return request.headers.get("X-Admin-Id", "local-owner")[:64]


# --- Pydantic Schemas ---


class AdminUserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=1, max_length=120)
    role: Literal["super_admin", "admin", "support", "user"] = "user"
    notes: str = Field(default="", max_length=500)


class AdminUserUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    role: Literal["super_admin", "admin", "support", "user"] | None = None
    status: Literal["active", "suspended"] | None = None
    notes: str | None = Field(default=None, max_length=500)


class ProviderCreate(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    provider_type: Literal[
        "ollama", "openai_compat", "llama_server", "groq", "gemini", "anthropic"
    ]
    base_url: str = Field(min_length=8, max_length=300)
    api_key: str | None = Field(default=None, max_length=300)
    enabled: bool = True
    priority: int = Field(default=10, ge=1, le=999)
    notes: str = Field(default="", max_length=500)


class ProviderUpdate(BaseModel):
    base_url: str | None = Field(default=None, min_length=8, max_length=300)
    api_key: str | None = Field(default=None, max_length=300)
    enabled: bool | None = None
    priority: int | None = Field(default=None, ge=1, le=999)
    notes: str | None = Field(default=None, max_length=500)


class ModelConfigCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    provider_id: str | None = None
    task_role: Literal[
        "general",
        "coding",
        "reasoning",
        "summarization",
        "tool_execution",
        "vision",
        "embedding",
    ] = "general"
    enabled: bool = True
    is_default: bool = False
    fallback_model: str | None = Field(default=None, max_length=120)


class ModelConfigUpdate(BaseModel):
    task_role: (
        Literal[
            "general",
            "coding",
            "reasoning",
            "summarization",
            "tool_execution",
            "vision",
            "embedding",
        ]
        | None
    ) = None
    enabled: bool | None = None
    is_default: bool | None = None
    fallback_model: str | None = Field(default=None, max_length=120)


# --- Overview ---


@router.get("/events", response_class=EventSourceResponse)
async def admin_events_stream(request: Request) -> AsyncIterable[ServerSentEvent]:
    """Stream live typed admin updates over SSE with periodic keepalive comments."""
    bus = get_admin_event_bus()
    async for ev in bus.subscribe(keepalive_seconds=15.0):
        if await request.is_disconnected():
            break
        yield ev


@router.get("/overview")
async def admin_overview(
    request: Request,
    days: int = Query(default=7, ge=1, le=365),
) -> dict[str, Any]:
    """Real-time aggregated admin overview (zero hardcoded demo metrics)."""
    settings = request.app.state.settings
    db = request.app.state.db
    mcp_client = request.app.state.mcp_client
    http_client = getattr(request.app.state, "http_client", None)

    analytics = await db.get_admin_analytics(days=days)
    providers = await db.list_providers()
    models = await db.list_model_configs()
    devices = await db.list_devices()
    llm_ok = await _probe_llm(
        settings.llm_base_url,
        client=http_client,
        headers=settings.llm_auth_headers,
    )
    rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)

    return {
        "analytics": analytics,
        "providers_total": len(providers),
        "providers_enabled": sum(1 for p in providers if p["enabled"]),
        "provider_available": llm_ok,
        "models_total": len(models),
        "models_enabled": sum(1 for m in models if m["enabled"]),
        "active_model": settings.model,
        "mcp_servers_ready": mcp_client.active_server_count(),
        "mcp_servers_total": len(mcp_client.server_statuses()),
        "tools_total": len(mcp_client.list_tools()),
        "tools_enabled": sum(1 for t in mcp_client.list_tools() if t.enabled),
        "devices_total": len(devices),
        "devices_online": sum(1 for d in devices if d["status"] == "online"),
        "rss_mb": rss_mb,
        "emergency_stopped": is_emergency_stopped(settings.db_path.parent.resolve()),
    }


# --- Users & RBAC ---


@router.get("/users")
async def admin_list_users(
    request: Request,
    search: str | None = Query(default=None),
    role: str | None = Query(default=None),
    user_status: str | None = Query(default=None, alias="status"),
) -> dict[str, Any]:
    users = await request.app.state.db.list_admin_users(
        search=search,
        role=role,
        status=user_status,
    )
    return {"users": users, "roles": list(ROLE_PERMISSIONS.keys())}


@router.post("/users", status_code=status.HTTP_201_CREATED)
async def admin_create_user(body: AdminUserCreate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    try:
        user = await db.create_admin_user(
            username=body.username,
            display_name=body.display_name,
            role=body.role,
            notes=body.notes,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Could not create user: {exc}",
        ) from exc
    await db.log_admin_audit(
        admin_id=_admin_actor(request),
        action="user.create",
        resource_type="admin_user",
        resource_id=user["id"],
        request_id=_req_id(request),
        details={"username": user["username"], "role": user["role"]},
    )
    publish_admin_event("user_changed", {"action": "create", "user_id": user["id"]})
    return user


@router.patch("/users/{user_id}")
async def admin_update_user(
    user_id: str,
    body: AdminUserUpdate,
    request: Request,
) -> dict[str, Any]:
    db = request.app.state.db
    updated = await db.update_admin_user(
        user_id,
        display_name=body.display_name,
        role=body.role,
        status=body.status,
        notes=body.notes,
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    await db.log_admin_audit(
        admin_id=_admin_actor(request),
        action="user.update",
        resource_type="admin_user",
        resource_id=user_id,
        request_id=_req_id(request),
        details=body.model_dump(exclude_none=True),
    )
    publish_admin_event("user_changed", {"action": "update", "user_id": user_id})
    return updated


@router.delete("/users/{user_id}")
async def admin_delete_user(user_id: str, request: Request) -> dict[str, Any]:
    if user_id == "local-owner":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete the primary local-owner account.",
        )
    db = request.app.state.db
    deleted = await db.delete_admin_user(user_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    await db.log_admin_audit(
        admin_id=_admin_actor(request),
        action="user.delete",
        resource_type="admin_user",
        resource_id=user_id,
        request_id=_req_id(request),
    )
    publish_admin_event("user_changed", {"action": "delete", "user_id": user_id})
    return {"id": user_id, "deleted": True}


# --- API Providers ---


@router.get("/providers")
async def admin_list_providers(request: Request) -> dict[str, Any]:
    providers = await request.app.state.db.list_providers()
    return {"providers": providers}


@router.post("/providers", status_code=status.HTTP_201_CREATED)
async def admin_create_provider(body: ProviderCreate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    master_secret = request.app.state.settings.api_token.get_secret_value()
    encrypted = encrypt_secret(body.api_key or "", master_secret) if body.api_key else ""
    try:
        provider = await db.create_provider(
            name=body.name,
            provider_type=body.provider_type,
            base_url=body.base_url,
            api_key_masked=_mask_secret(body.api_key),
            api_key_encrypted=encrypted,
            enabled=body.enabled,
            priority=body.priority,
            notes=body.notes,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Could not create provider: {exc}",
        ) from exc
    invalidate_models_cache()
    await db.log_admin_audit(
        admin_id=_admin_actor(request),
        action="provider.create",
        resource_type="provider",
        resource_id=provider["id"],
        request_id=_req_id(request),
        details={"name": provider["name"], "provider_type": provider["provider_type"]},
    )
    publish_admin_event("provider_changed", {"action": "create", "provider_id": provider["id"]})
    return provider


@router.patch("/providers/{provider_id}")
async def admin_update_provider(
    provider_id: str,
    body: ProviderUpdate,
    request: Request,
) -> dict[str, Any]:
    db = request.app.state.db
    master_secret = request.app.state.settings.api_token.get_secret_value()
    masked = _mask_secret(body.api_key) if body.api_key is not None else None
    encrypted = encrypt_secret(body.api_key, master_secret) if body.api_key is not None else None
    updated = await db.update_provider(
        provider_id,
        base_url=body.base_url,
        api_key_masked=masked,
        api_key_encrypted=encrypted,
        enabled=body.enabled,
        priority=body.priority,
        notes=body.notes,
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Provider not found.")
    invalidate_models_cache()
    await db.log_admin_audit(
        admin_id=_admin_actor(request),
        action="provider.update",
        resource_type="provider",
        resource_id=provider_id,
        request_id=_req_id(request),
        details={
            k: v
            for k, v in body.model_dump(exclude_none=True).items()
            if k != "api_key"
        },
    )
    publish_admin_event("provider_changed", {"action": "update", "provider_id": provider_id})
    return updated


@router.delete("/providers/{provider_id}")
async def admin_delete_provider(provider_id: str, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    deleted = await db.delete_provider(provider_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Provider not found.")
    invalidate_models_cache()
    await db.log_admin_audit(
        admin_id=_admin_actor(request),
        action="provider.delete",
        resource_type="provider",
        resource_id=provider_id,
        request_id=_req_id(request),
    )
    publish_admin_event("provider_changed", {"action": "delete", "provider_id": provider_id})
    return {"id": provider_id, "deleted": True}


@router.post("/providers/{provider_id}/test")
async def admin_test_provider(provider_id: str, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    provider = await db.get_provider_with_secret(provider_id)
    if provider is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Provider not found.")
    master_secret = request.app.state.settings.api_token.get_secret_value()
    raw_key = decrypt_secret(str(provider.get("api_key_encrypted") or ""), master_secret)
    headers = provider_auth_headers(str(provider.get("provider_type") or ""), raw_key)
    probe_url = f"{str(provider['base_url']).rstrip('/')}/models"
    http_client = getattr(request.app.state, "http_client", None)
    t0 = time.perf_counter()
    ok = False
    status_code = 0
    error = ""
    try:
        if http_client is not None:
            resp = await http_client.get(probe_url, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=2.5) as tmp:
                resp = await tmp.get(probe_url, headers=headers)
        status_code = resp.status_code
        ok = resp.status_code < 400
    except (httpx.HTTPError, OSError) as exc:
        error = str(exc)
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    await db.log_admin_audit(
        admin_id=_admin_actor(request),
        action="provider.test",
        resource_type="provider",
        resource_id=provider_id,
        result="ok" if ok else "error",
        request_id=_req_id(request),
        details={"latency_ms": latency_ms, "status_code": status_code},
    )
    return {
        "provider_id": provider_id,
        "name": provider["name"],
        "reachable": ok,
        "status_code": status_code,
        "latency_ms": latency_ms,
        "error": error,
    }


# --- AI Models ---


@router.get("/models")
async def admin_list_models(request: Request) -> dict[str, Any]:
    models = await request.app.state.db.list_model_configs()
    return {"models": models}


@router.post("/models", status_code=status.HTTP_201_CREATED)
async def admin_create_model(body: ModelConfigCreate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    try:
        model = await db.create_model_config(
            name=body.name,
            provider_id=body.provider_id,
            task_role=body.task_role,
            enabled=body.enabled,
            is_default=body.is_default,
            fallback_model=body.fallback_model,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Could not create model config: {exc}",
        ) from exc
    invalidate_models_cache()
    await db.log_admin_audit(
        admin_id=_admin_actor(request),
        action="model.create",
        resource_type="model",
        resource_id=model["id"],
        request_id=_req_id(request),
        details={"name": model["name"], "task_role": model["task_role"]},
    )
    publish_admin_event("model_changed", {"action": "create", "model_id": model["id"]})
    return model


@router.patch("/models/{model_id}")
async def admin_update_model(
    model_id: str,
    body: ModelConfigUpdate,
    request: Request,
) -> dict[str, Any]:
    db = request.app.state.db
    updated = await db.update_model_config(
        model_id,
        task_role=body.task_role,
        enabled=body.enabled,
        is_default=body.is_default,
        fallback_model=body.fallback_model,
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found.")
    invalidate_models_cache()
    await db.log_admin_audit(
        admin_id=_admin_actor(request),
        action="model.update",
        resource_type="model",
        resource_id=model_id,
        request_id=_req_id(request),
        details=body.model_dump(exclude_none=True),
    )
    publish_admin_event("model_changed", {"action": "update", "model_id": model_id})
    return updated


@router.delete("/models/{model_id}")
async def admin_delete_model(model_id: str, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    deleted = await db.delete_model_config(model_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found.")
    invalidate_models_cache()
    await db.log_admin_audit(
        admin_id=_admin_actor(request),
        action="model.delete",
        resource_type="model",
        resource_id=model_id,
        request_id=_req_id(request),
    )
    publish_admin_event("model_changed", {"action": "delete", "model_id": model_id})
    return {"id": model_id, "deleted": True}


# --- Agents, MCP & Tools ---


@router.get("/agents")
async def admin_agents(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    recent_runs = await request.app.state.db.list_recent_task_runs(limit=25)
    jobs = await request.app.state.db.list_scheduled_jobs()
    return {
        "runtime": {
            "primary_model": settings.model,
            "fast_model": settings.fast_model,
            "heavy_model": settings.resolved_heavy_model,
            "vision_model": settings.vision_model,
            "routing_enabled": settings.routing_enabled,
            "max_steps": settings.max_steps,
            "task_timeout_seconds": settings.task_timeout_seconds,
            "approval_timeout_seconds": settings.approval_timeout_seconds,
            "context_window": settings.context_window,
            "context_prune_ratio": settings.context_prune_ratio,
        },
        "scheduled_jobs_count": len(jobs),
        "recent_runs": recent_runs,
    }


@router.get("/mcp")
async def admin_mcp(request: Request) -> dict[str, Any]:
    mcp_client = request.app.state.mcp_client
    statuses = mcp_client.server_statuses()
    tools = mcp_client.list_tools()
    servers = []
    for srv_name, srv_status in statuses.items():
        srv_tools = [t for t in tools if t.server_name == srv_name]
        servers.append(
            {
                "name": srv_name,
                "status": srv_status,
                "tools_total": len(srv_tools),
                "tools_enabled": sum(1 for t in srv_tools if t.enabled),
            }
        )
    return {
        "servers": servers,
        "tools": [
            {
                "name": t.name,
                "server_name": t.server_name,
                "risk_tier": t.risk_tier,
                "enabled": t.enabled,
                "available": t.available,
                "description": t.description,
            }
            for t in tools
        ],
    }


# --- Analytics & CSV Export ---


@router.get("/analytics")
async def admin_analytics(
    request: Request,
    days: int = Query(default=7, ge=1, le=365),
) -> dict[str, Any]:
    return await request.app.state.db.get_admin_analytics(days=days)


@router.get("/analytics/export")
async def admin_analytics_export(
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
) -> Response:
    data = await request.app.state.db.get_admin_analytics(days=days)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["metric", "value"])
    for key in (
        "window_days",
        "users_total",
        "users_active",
        "sessions_total",
        "total_requests",
        "failed_requests",
        "error_rate",
        "tokens_consumed",
        "tool_executions",
        "avg_tool_ms",
    ):
        writer.writerow([_csv_safe(key), _csv_safe(data.get(key, ""))])
    writer.writerow([])
    writer.writerow(["date", "requests"])
    for row in data["daily_requests"]:
        writer.writerow([_csv_safe(row["date"]), _csv_safe(row["count"])])
    await request.app.state.db.log_admin_audit(
        admin_id=_admin_actor(request),
        action="analytics.export_csv",
        resource_type="analytics",
        resource_id=f"{days}d",
        request_id=_req_id(request),
    )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="liteagent_analytics_{days}d.csv"'},
    )


# --- Performance, System Health, Security, Configuration & Audit ---


@router.get("/performance")
async def admin_performance(
    request: Request,
    days: int = Query(default=7, ge=1, le=365),
    model: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    request_type: str | None = Query(default=None),
) -> dict[str, Any]:
    from liteagent.telemetry import get_telemetry_store

    analytics = await request.app.state.db.get_admin_analytics(days=days)
    mem_store = getattr(request.app.state, "memory_store", None)
    live = get_telemetry_store().aggregate(
        days=days,
        model=model or None,
        provider=provider or None,
        request_type=request_type or None,
    )
    return {
        "window_days": days,
        "latency": analytics["latency"],
        "avg_tool_ms": analytics["avg_tool_ms"],
        "error_rate": analytics["error_rate"],
        "model_distribution": analytics["model_distribution"],
        "live_telemetry": live,
        "cache_stats": {
            "health_llm": _LLM_PROBE_CACHE.stats(),
            "metrics_summary": _METRICS_CACHE.stats(),
            "memory_embed": mem_store._embed_cache.stats() if mem_store is not None else {},
        },
    }


@router.get("/system-health")
async def admin_system_health(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    http_client = getattr(request.app.state, "http_client", None)
    mcp_client = request.app.state.mcp_client
    scheduler = getattr(request.app.state, "scheduler", None)
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage(str(settings.workspace_root.resolve()))
    rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
    llm_ok = await _probe_llm(
        settings.llm_base_url,
        client=http_client,
        headers=settings.llm_auth_headers,
    )
    return {
        "status": "ok" if getattr(request.app.state, "journal_mode", "") == "wal" else "degraded",
        "version": __version__,
        "database": {
            "journal_mode": getattr(request.app.state, "journal_mode", "unknown"),
            "schema_version": int(getattr(request.app.state, "schema_version", 0)),
            "path": str(settings.db_path),
        },
        "provider_reachable": llm_ok,
        "scheduler_running": bool(scheduler is not None),
        "redis_configured": False,
        "mcp_servers": mcp_client.server_statuses(),
        "resources": {
            "cpu_percent": psutil.cpu_percent(interval=0.05),
            "ram_used_gb": round(vm.used / (1024**3), 2),
            "ram_total_gb": round(vm.total / (1024**3), 2),
            "ram_percent": vm.percent,
            "disk_free_gb": round(disk.free / (1024**3), 2),
            "disk_total_gb": round(disk.total / (1024**3), 2),
            "hub_rss_mb": rss_mb,
            "rss_budget_mb": 300,
        },
    }


@router.get("/security")
async def admin_security(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    return {
        "auth_mode": "Bearer (secrets.compare_digest constant-time)",
        "loopback_only_default": not settings.allow_non_loopback,
        "host": settings.host,
        "port": settings.port,
        "host_control_enabled": settings.host_control_enabled,
        "tier1_require_approval": settings.tier1_require_approval,
        "emergency_stopped": is_emergency_stopped(settings.db_path.parent.resolve()),
        "allowed_roots": [str(p) for p in settings.resolved_allowed_roots],
        "rbac_matrix": ROLE_PERMISSIONS,
    }


@router.get("/configuration")
async def admin_configuration(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    return {
        "host": settings.host,
        "port": settings.port,
        "allow_non_loopback": settings.allow_non_loopback,
        "api_token": "<REDACTED>",
        "admin_username": settings.admin_username,
        "admin_password": "<REDACTED>",
        "llm_base_url": settings.llm_base_url,
        "model": settings.model,
        "fast_model": settings.fast_model,
        "heavy_model": settings.resolved_heavy_model,
        "vision_model": settings.vision_model,
        "embedding_model": settings.embedding_model,
        "embedding_dim": settings.embedding_dim,
        "routing_enabled": settings.routing_enabled,
        "host_control_enabled": settings.host_control_enabled,
        "browser_headless": settings.browser_headless,
        "max_steps": settings.max_steps,
        "task_timeout_seconds": settings.task_timeout_seconds,
        "approval_timeout_seconds": settings.approval_timeout_seconds,
        "context_window": settings.context_window,
        "context_prune_ratio": settings.context_prune_ratio,
        "allowed_roots": [str(p) for p in settings.resolved_allowed_roots],
    }


@router.get("/audit-logs")
async def admin_audit_logs(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    search: str | None = Query(default=None),
    result: str | None = Query(default=None),
) -> dict[str, Any]:
    db = request.app.state.db
    admin_logs = await db.list_admin_audit_logs(
        limit=limit,
        search=search,
        result_filter=result,
    )
    tool_logs = await db.list_tool_audit_log(limit=limit)
    return {"admin_logs": admin_logs, "tool_logs": tool_logs}

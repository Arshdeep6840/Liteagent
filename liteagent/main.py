"""FastAPI application entrypoint and lifespan manager for LiteAgent."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from liteagent import __version__
from liteagent.agent.approvals import ApprovalManager
from liteagent.agent.event_bus import SessionEventBus
from liteagent.agent.mcp_client import MCPClientManager
from liteagent.agent.router import ModelRouter
from liteagent.agent.runtime import AgentRuntime
from liteagent.api import (
    admin,
    approvals,
    chat,
    control,
    data,
    events,
    health,
    jobs,
    memory,
    metrics,
    models,
    notifications,
    permissions,
    profile,
    rag,
    sessions,
    tokens,
    tools,
    voice,
)
from liteagent.api import providers as providers_api
from liteagent.api import sync as sync_api
from liteagent.config import get_settings
from liteagent.control.permission_manager import PermissionManager
from liteagent.db import Database
from liteagent.logging_config import configure_logging
from liteagent.memory import MemoryStore
from liteagent.providers import AIProviderRegistry
from liteagent.rag.embedder import OllamaEmbedder
from liteagent.rag.store import RAGStore
from liteagent.scheduler import ProactiveScheduler
from liteagent.scheduler.notifications import NotificationService
from liteagent.sync import SyncService
from liteagent.tools import ToolExecutionService, ToolRegistry
from liteagent.voice import (
    LazyPiperTTS,
    LazyWhisperSTT,
    OpenWakeWordEngine,
    VoiceCommandOrchestrator,
)

CLIENT_DIR = Path(__file__).resolve().parents[1] / "client"
ANDROID_APK_PATH = CLIENT_DIR / "downloads" / "LiteAgent-arm64.apk"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize logging, SQLite WAL+FTS5+vec, RAG, approvals, router, event bus, MCP, runtime."""
    settings = get_settings()
    configure_logging(
        log_path=settings.db_path.parent / "liteagent.log",
        api_token=settings.api_token.get_secret_value(),
    )
    settings.workspace_root.mkdir(parents=True, exist_ok=True)

    db = Database(db_path=settings.db_path, embedding_dim=settings.embedding_dim)
    journal_mode = await db.init_schema()
    await db.ensure_admin_defaults(
        llm_base_url=settings.llm_base_url,
        default_model=settings.model,
        embedding_model=settings.embedding_model,
    )
    await db.set_embedding_contract(
        settings.embedding_model,
        settings.embedding_dim,
        settings.embedding_version,
    )

    embedder = OllamaEmbedder(
        llm_base_url=settings.llm_base_url,
        model=settings.embedding_model,
        api_key=settings.llm_api_key.get_secret_value() if settings.llm_api_key else None,
    )
    rag_store = RAGStore(settings=settings, db=db, embedder=embedder)
    await rag_store.start()
    memory_store = MemoryStore(
        db=db,
        embedder=embedder,
        dedup_threshold=settings.memory_dedup_threshold,
        max_inject=settings.memory_max_inject,
    )

    event_bus = SessionEventBus()
    notifications = NotificationService(
        event_bus=event_bus,
        ntfy_url=settings.ntfy_url,
        db=db,
    )
    await notifications.start()
    approval_manager = ApprovalManager(
        db=db,
        default_timeout_seconds=settings.approval_timeout_seconds,
        notifications=notifications,
    )
    permission_manager = PermissionManager(db=db)
    model_router = ModelRouter(settings=settings)
    mcp_client = MCPClientManager(
        settings=settings,
        db=db,
        approval_manager=approval_manager,
        permission_manager=permission_manager,
    )
    await mcp_client.initialize()

    provider_registry = AIProviderRegistry(settings)
    tool_registry = ToolRegistry()
    await tool_registry.sync_to_db(db)
    tool_execution_service = ToolExecutionService(
        registry=tool_registry,
        db=db,
        settings=settings,
        approval_manager=approval_manager,
        memory_store=memory_store,
        rag_store=rag_store,
    )

    runtime = AgentRuntime(
        settings=settings,
        db=db,
        mcp_client=mcp_client,
        event_bus=event_bus,
        notifications=notifications,
        tool_registry=tool_registry,
        tool_service=tool_execution_service,
        provider_registry=provider_registry,
    )
    scheduler = ProactiveScheduler(
        settings=settings,
        db=db,
        runtime=runtime,
        rag_store=rag_store,
        watch_dirs=[settings.workspace_root],
        notifications=notifications,
    )
    if settings.scheduler_enabled:
        await scheduler.start()

    app.state.settings = settings
    app.state.db = db
    app.state.journal_mode = journal_mode
    app.state.schema_version = await db.get_schema_version()
    app.state.http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(1.5, connect=0.8),
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
    )
    app.state.rag_store = rag_store
    app.state.memory_store = memory_store
    app.state.approval_manager = approval_manager
    app.state.permission_manager = permission_manager
    app.state.event_bus = event_bus
    app.state.notifications = notifications
    app.state.model_router = model_router
    app.state.mcp_client = mcp_client
    app.state.runtime = runtime
    app.state.scheduler = scheduler
    app.state.provider_registry = provider_registry
    app.state.tool_registry = tool_registry
    app.state.tool_execution_service = tool_execution_service
    app.state.sync_service = SyncService(db, settings)
    app.state.stt = LazyWhisperSTT()
    app.state.tts = LazyPiperTTS()
    app.state.wakeword = OpenWakeWordEngine()
    app.state.voice_orchestrator = VoiceCommandOrchestrator()

    try:
        yield
    finally:
        app.state.wakeword.unload()
        app.state.stt.unload()
        app.state.tts.unload()
        await notifications.close()
        await scheduler.close()
        await runtime.close()
        await mcp_client.close()
        await rag_store.close()
        await embedder.close()
        await model_router.close()
        await provider_registry.close()
        await app.state.http_client.aclose()


def _default_cors_origins() -> list[str]:
    try:
        return get_settings().cors_origins
    except Exception:
        return [
            "http://127.0.0.1:8000",
            "http://localhost:8000",
            "http://127.0.0.1:3000",
            "http://localhost:3000",
        ]


app = FastAPI(
    title="LiteAgent Hub",
    version=__version__,
    description="Local-first AI Assistant Hub",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_default_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "If-None-Match",
        "X-Request-ID",
        "Accept",
        "Cache-Control",
        "ngrok-skip-browser-warning",
    ],
)

_AUTH_RATE_LIMITED_PATHS = frozenset({"/api/v1/admin/login", "/api/v1/tokens/generate"})
_RATE_BUCKETS: dict[tuple[str, str], deque[float]] = defaultdict(deque)


@app.middleware("http")
async def security_and_limits_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
    """Enforce body size limits, auth rate limiting, security headers, and perf diagnostics."""
    try:
        cfg = get_settings()
    except Exception:
        cfg = None

    if cfg is not None:
        cl_header = request.headers.get("content-length")
        if cl_header and cl_header.isdigit() and int(cl_header) > cfg.max_request_bytes:
            return JSONResponse(
                status_code=413,
                content={"detail": f"Request body exceeds {cfg.max_request_bytes} bytes."},
            )
        if cfg.rate_limit_enabled and request.url.path in _AUTH_RATE_LIMITED_PATHS:
            if request.method == "POST":
                client_ip = request.client.host if request.client else "unknown"
                bucket = _RATE_BUCKETS[(client_ip, request.url.path)]
                now = time.monotonic()
                window_start = now - 60.0
                while bucket and bucket[0] < window_start:
                    bucket.popleft()
                if len(bucket) >= cfg.auth_rate_limit_per_minute:
                    return JSONResponse(
                        status_code=429,
                        headers={"Retry-After": "60"},
                        content={"detail": "Too many requests. Please wait a minute and retry."},
                    )
                bucket.append(now)

    request_id = request.headers.get("X-Request-ID") or uuid4().hex[:12]
    t0 = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time-Ms"] = f"{elapsed_ms:.2f}"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


app.include_router(health.router)
app.include_router(sessions.router)
app.include_router(chat.router)
app.include_router(approvals.router)
app.include_router(rag.router)
app.include_router(tools.router)
app.include_router(events.router)
app.include_router(notifications.router)
app.include_router(voice.router)
app.include_router(voice.ws_router)
app.include_router(memory.router)
app.include_router(jobs.router)
app.include_router(metrics.router)
app.include_router(models.router)
app.include_router(control.router)
app.include_router(permissions.router)
app.include_router(admin.auth_router)
app.include_router(admin.router)
app.include_router(profile.public_router)
app.include_router(profile.admin_router)
app.include_router(tokens.router)
app.include_router(sync_api.router)
app.include_router(providers_api.router)
app.include_router(data.router)


@app.get("/api/v1/downloads/android/info")
async def android_download_info() -> dict[str, object]:
    """Public metadata for the downloadable Android release APK."""
    if not ANDROID_APK_PATH.is_file():
        return {
            "available": False,
            "filename": "LiteAgent.apk",
            "size_bytes": 0,
            "size_mb": 0.0,
            "arch": "arm64-v8a",
            "download_url": "/download/android",
        }
    size_bytes = ANDROID_APK_PATH.stat().st_size
    return {
        "available": True,
        "filename": "LiteAgent.apk",
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
        "arch": "arm64-v8a",
        "download_url": "/download/android",
    }


@app.get("/download/android")
async def download_android_apk() -> FileResponse:
    """Serve the built Android arm64 release APK with proper install MIME type."""
    if not ANDROID_APK_PATH.is_file():
        raise HTTPException(
            status_code=404,
            detail="Android APK has not been built yet on this server.",
        )
    return FileResponse(
        path=ANDROID_APK_PATH,
        media_type="application/vnd.android.package-archive",
        filename="LiteAgent.apk",
    )


if CLIENT_DIR.is_dir():
    app.mount("/", StaticFiles(directory=CLIENT_DIR, html=True), name="client")


def run() -> None:
    """Run Uvicorn bound strictly to configured loopback host."""
    settings = get_settings()
    uvicorn.run("liteagent.main:app", host=settings.host, port=settings.port)


if __name__ == "__main__":
    run()

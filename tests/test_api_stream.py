"""API SSE streaming, cancellation, HITL approve/reject/modify/timeout, and MCP isolation tests."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from httpx import ASGITransport, AsyncClient
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from liteagent.agent.approvals import ApprovalManager
from liteagent.agent.mcp_client import MCPClientManager
from liteagent.agent.runtime import AgentRuntime
from liteagent.api import approvals, chat, health, sessions
from liteagent.config import Settings, get_settings
from liteagent.db import Database
from liteagent.main import CLIENT_DIR

REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_TOKEN = "liteagent-phase1-test-token-32chars-minimum-0123456789"


def _build_test_app(
    tmp_path: Path,
    *,
    model_factory: Any = None,
    approval_timeout: float = 10.0,
    mcp_servers: dict[str, Any] | None = None,
) -> tuple[FastAPI, Settings]:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    mcp_cfg = tmp_path / "mcp_servers.json"
    repo_root = Path(__file__).resolve().parents[1]

    default_servers = mcp_servers or {
        "servers": {
            "workspace_fs": {
                "transport": "stdio",
                "command": "python",
                "args": [str(repo_root / "mcp_servers" / "workspace_fs.py")],
                "enabled": True,
                "tool_tiers": {"list_files": 0, "read_file": 0, "write_file": 1},
            }
        }
    }
    mcp_cfg.write_text(json.dumps(default_servers), encoding="utf-8")

    settings = Settings(
        api_token=TEST_TOKEN,
        db_path=tmp_path / "test.db",
        workspace_root=ws,
        mcp_config_path=mcp_cfg,
        approval_timeout_seconds=approval_timeout,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(db_path=settings.db_path)
        journal_mode = await db.initialize()
        approval_manager = ApprovalManager(
            db=db,
            default_timeout_seconds=settings.approval_timeout_seconds,
        )
        mcp_client = MCPClientManager(
            settings=settings,
            db=db,
            approval_manager=approval_manager,
        )
        await mcp_client.initialize()
        runtime = AgentRuntime(
            settings=settings,
            db=db,
            mcp_client=mcp_client,
            model_factory=model_factory,
        )
        app.state.settings = settings
        app.state.db = db
        app.state.journal_mode = journal_mode
        app.state.approval_manager = approval_manager
        app.state.mcp_client = mcp_client
        app.state.runtime = runtime
        try:
            yield
        finally:
            await mcp_client.close()

    app = FastAPI(lifespan=lifespan)
    app.dependency_overrides[get_settings] = lambda: settings
    app.include_router(health.router)
    app.include_router(sessions.router)
    app.include_router(chat.router)
    app.include_router(approvals.router)
    if CLIENT_DIR.is_dir():
        app.mount("/", StaticFiles(directory=CLIENT_DIR, html=True), name="client")
    return app, settings


@asynccontextmanager
async def _live_server(app: FastAPI) -> AsyncIterator[str]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110
        await asyncio.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


async def test_sse_streaming_and_health_rss(tmp_path: Path) -> None:
    async def stream_fn(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        yield "Hello "
        yield "Phase 1!"

    app, _ = _build_test_app(
        tmp_path,
        model_factory=lambda _m: FunctionModel(stream_function=stream_fn),
    )
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            h = (await client.get("/api/v1/health")).json()
            assert h["journal_mode"] == "wal"
            assert h["rss_mb"] < 300.0
            assert h["active_mcp_servers"] == 1

            r = await client.post(
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "Say hello"},
            )
            assert r.status_code == 200
            assert "Hello " in r.text
            assert "Phase 1!" in r.text


async def test_hitl_approve_modify_reject_and_timeout(tmp_path: Path) -> None:
    async def write_fn(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="write_file",
                    json_args='{"path": "out.txt", "content": "initial"}',
                )
            }
        else:
            yield f"Result: {messages[-1].parts[0].content}"

    app, settings = _build_test_app(
        tmp_path,
        model_factory=lambda _m: FunctionModel(stream_function=write_fn),
    )
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with _live_server(app) as base_url:
        async with AsyncClient(base_url=base_url, timeout=15.0) as client:
            async def run_and_decide(
                decision: str,
                modified_args: dict[str, Any] | None = None,
            ) -> list[tuple[str, dict[str, Any]]]:
                events: list[tuple[str, dict[str, Any]]] = []
                async with client.stream(
                    "POST",
                    "/api/v1/chat/stream",
                    headers=headers,
                    json={"prompt": "Write out.txt"},
                ) as resp:
                    cur_ev = "message"
                    async for raw in resp.aiter_lines():
                        line = raw.strip()
                        if line.startswith("event:"):
                            cur_ev = line[6:].strip()
                        elif line.startswith("data:"):
                            data = json.loads(line[5:].strip())
                            events.append((cur_ev, data))
                            if cur_ev == "approval_required":
                                body: dict[str, Any] = {"decision": decision}
                                if modified_args is not None:
                                    body["modified_args"] = modified_args
                                res = await client.post(
                                    f"/api/v1/approvals/{data['approval_id']}",
                                    headers=headers,
                                    json=body,
                                )
                                assert res.status_code == 200
                return events

            # 1) Approve
            evs1 = await run_and_decide("approve")
            run1 = next(e[1]["task_run_id"] for e in evs1 if e[0] == "done")
            audit1 = await app.state.db.list_tool_audit(run1)
            assert audit1[0]["approval_status"] == "approved"
            assert (settings.workspace_root / "out.txt").read_text(encoding="utf-8") == "initial"

            # 2) Modify
            evs2 = await run_and_decide(
                "modify",
                modified_args={"path": "out.txt", "content": "edited"},
            )
            run2 = next(e[1]["task_run_id"] for e in evs2 if e[0] == "done")
            audit2 = await app.state.db.list_tool_audit(run2)
            assert audit2[0]["approval_status"] == "modified"
            assert (settings.workspace_root / "out.txt").read_text(encoding="utf-8") == "edited"

            # 3) Reject
            evs3 = await run_and_decide("reject")
            run3 = next(e[1]["task_run_id"] for e in evs3 if e[0] == "done")
            audit3 = await app.state.db.list_tool_audit(run3)
            assert audit3[0]["approval_status"] == "rejected"
            assert (settings.workspace_root / "out.txt").read_text(encoding="utf-8") == "edited"

    # 4) Timeout auto-reject
    app_to, _ = _build_test_app(
        tmp_path / "to",
        approval_timeout=0.2,
        model_factory=lambda _m: FunctionModel(stream_function=write_fn),
    )
    async with app_to.router.lifespan_context(app_to):
        async with AsyncClient(
            transport=ASGITransport(app=app_to),
            base_url="http://127.0.0.1:8000",
        ) as c:
            r = await c.post(
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "Write out.txt"},
            )
            assert r.status_code == 200
            assert "timeout" in r.text


async def test_cancellation_and_crashed_mcp_server_isolation(tmp_path: Path) -> None:
    async def slow_fn(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        yield "start "
        await asyncio.sleep(5.0)
        yield "never"

    mixed_cfg = {
        "servers": {
            "broken": {
                "transport": "stdio",
                "command": "python",
                "args": ["-c", "import sys; sys.exit(1)"],
                "enabled": True,
            },
            "workspace_fs": {
                "transport": "stdio",
                "command": "python",
                "args": [str(REPO_ROOT / "mcp_servers" / "workspace_fs.py")],
                "enabled": True,
                "tool_tiers": {"list_files": 0, "read_file": 0, "write_file": 1},
            },
        }
    }
    app, _ = _build_test_app(
        tmp_path,
        model_factory=lambda _m: FunctionModel(stream_function=slow_fn),
        mcp_servers=mixed_cfg,
    )
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with _live_server(app) as base_url:
        async with AsyncClient(base_url=base_url, timeout=15.0) as client:
            h = (await client.get("/api/v1/health")).json()
            assert h["mcp_servers"]["broken"] == "error"
            assert h["mcp_servers"]["workspace_fs"] == "ready"

            async with client.stream(
                "POST",
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "Slow task"},
            ) as resp:
                cur_ev = "message"
                async for raw in resp.aiter_lines():
                    line = raw.strip()
                    if line.startswith("event:"):
                        cur_ev = line[6:].strip()
                    elif line.startswith("data:") and cur_ev == "status":
                        data = json.loads(line[5:].strip())
                        cancel = await client.post(
                            f"/api/v1/tasks/{data['task_run_id']}/cancel",
                            headers=headers,
                        )
                        assert cancel.status_code == 200
                        assert cancel.json()["cancelled"] is True
                        break

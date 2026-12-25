"""Tests for two-stage model routing, CORS config, and cross-device late-join sync."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import ValidationError
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from liteagent.agent.approvals import ApprovalManager
from liteagent.agent.event_bus import SessionEventBus
from liteagent.agent.mcp_client import MCPClientManager
from liteagent.agent.router import ModelRouter
from liteagent.agent.runtime import AgentRuntime
from liteagent.api import approvals, chat, events, sessions
from liteagent.config import Settings, get_settings
from liteagent.db import Database
from tests.test_api_stream import REPO_ROOT, TEST_TOKEN, _live_server


async def test_router_disabled_heuristics_classifier_and_fallbacks() -> None:
    # 1. Default routing_enabled=False -> zero classifier calls, uses primary/heavy model
    s_off = Settings(api_token=TEST_TOKEN, model="qwen3:8b", fast_model="qwen3:4b")
    assert s_off.routing_enabled is False
    r_off = ModelRouter(s_off)
    try:
        with patch.object(r_off, "_classify_with_fast_model", new=AsyncMock()) as spy:
            d = await r_off.route("Hi!")
            assert d.model == "qwen3:8b"
            assert d.stage == "routing_disabled"
            spy.assert_not_awaited()
    finally:
        await r_off.close()

    # 2. routing_enabled=True -> Stage 1 heuristics & Stage 2 classifier + fallbacks
    s_on = Settings(
        api_token=TEST_TOKEN,
        model="qwen3:8b",
        heavy_model="qwen3:14b",
        fast_model="qwen3:4b",
        routing_enabled=True,
        router_timeout_seconds=0.15,
    )
    r_on = ModelRouter(s_on)
    try:
        ov = await r_on.route("Hi", model_override="custom:7b")
        assert ov.model == "custom:7b" and ov.stage == "override"

        att = await r_on.route("Hi", has_attachments=True)
        assert att.model == "qwen3:14b" and att.stage == "heuristic"

        tool_intent = await r_on.route("Please write a file in workspace")
        assert tool_intent.model == "qwen3:14b" and tool_intent.stage == "heuristic"

        async def _fast(_p: str) -> str:
            return '{"route": "fast", "reason": "simple greeting"}'

        r_on._classify_with_fast_model = _fast  # type: ignore[method-assign]
        fast_d = await r_on.route("Hello!")
        assert fast_d.model == "qwen3:4b" and fast_d.stage == "classifier"

        async def _malformed(_p: str) -> str:
            return "not-valid-json"

        r_on._classify_with_fast_model = _malformed  # type: ignore[method-assign]
        bad_d = await r_on.route("Hello!")
        assert bad_d.model == "qwen3:14b" and bad_d.stage == "fallback"

        async def _slow(_p: str) -> str:
            await asyncio.sleep(0.5)
            return '{"route": "fast", "reason": "late"}'

        r_on._classify_with_fast_model = _slow  # type: ignore[method-assign]
        to_d = await r_on.route("Hello!")
        assert to_d.model == "qwen3:14b" and to_d.stage == "fallback"
    finally:
        await r_on.close()


def test_cors_rejects_wildcard_with_bearer_auth() -> None:
    with pytest.raises(ValidationError, match="Wildcard"):
        Settings(api_token=TEST_TOKEN, cors_origins=["*"])


async def test_late_join_approval_replay_and_zero_queue_leaks(tmp_path: Path) -> None:
    async def write_fn(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="write_file",
                    json_args='{"path": "phone.txt", "content": "approved-from-phone"}',
                )
            }
        else:
            yield "Phone approved!"

    ws = tmp_path / "workspace"
    ws.mkdir()
    cfg = tmp_path / "mcp.json"
    cfg.write_text(
        json.dumps(
            {
                "servers": {
                    "workspace_fs": {
                        "command": "python",
                        "args": [str(REPO_ROOT / "mcp_servers" / "workspace_fs.py")],
                        "enabled": True,
                        "tool_tiers": {"list_files": 0, "read_file": 0, "write_file": 1},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    settings = Settings(
        api_token=TEST_TOKEN,
        db_path=tmp_path / "sync.db",
        workspace_root=ws,
        mcp_config_path=cfg,
    )
    db = Database(settings.db_path)
    journal_mode = await db.initialize()
    am = ApprovalManager(db)
    eb = SessionEventBus()
    mc = MCPClientManager(settings, db, am)
    await mc.initialize()
    rt = AgentRuntime(
        settings,
        db,
        mc,
        event_bus=eb,
        model_factory=lambda _m: FunctionModel(stream_function=write_fn),
    )

    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings
    app.state.db = db
    app.state.journal_mode = journal_mode
    app.state.approval_manager = am
    app.state.event_bus = eb
    app.state.mcp_client = mc
    app.state.runtime = rt
    for r in (sessions.router, chat.router, approvals.router, events.router):
        app.include_router(r)

    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    try:
        async with _live_server(app) as base_url:
            async with (
                AsyncClient(base_url=base_url) as client_a,
                AsyncClient(base_url=base_url) as client_b,
            ):
                # Auth & 404 checks on /events
                assert (await client_b.get("/api/v1/sessions/missing/events")).status_code == 401
                assert (
                    await client_b.get("/api/v1/sessions/missing/events", headers=headers)
                ).status_code == 404

                sess = (
                    await client_a.post(
                        "/api/v1/sessions",
                        headers=headers,
                        json={"title": "Late Join"},
                    )
                ).json()
                sid = sess["id"]

                # Start Client A stream (pauses at waiting_approval)
                a_events: list[str] = []

                async def _consume_a() -> None:
                    async with client_a.stream(
                        "POST",
                        "/api/v1/chat/stream",
                        headers=headers,
                        json={"prompt": "Write phone.txt", "session_id": sid},
                    ) as resp:
                        async for line in resp.aiter_lines():
                            if line.startswith("event:"):
                                a_events.append(line.split(":", 1)[1].strip())

                task_a = asyncio.create_task(_consume_a())

                # Wait until task is paused in waiting_approval BEFORE Client B connects
                for _ in range(150):
                    if am._pending:
                        break
                    await asyncio.sleep(0.02)
                assert am._pending, "Task did not reach waiting_approval"

                # Connect Client B *after* pause -> must immediately replay approval_required
                b_events: list[str] = []
                async with client_b.stream(
                    "GET",
                    f"/api/v1/sessions/{sid}/events",
                    headers=headers,
                ) as resp_b:
                    cur_ev = ""
                    async for line in resp_b.aiter_lines():
                        if line.startswith("event:"):
                            cur_ev = line.split(":", 1)[1].strip()
                            b_events.append(cur_ev)
                        elif line.startswith("data:") and cur_ev == "approval_required":
                            payload = json.loads(line.split(":", 1)[1].strip())
                            dec = await client_b.post(
                                f"/api/v1/approvals/{payload['approval_id']}",
                                headers=headers,
                                json={"decision": "approve"},
                            )
                            assert dec.status_code == 200
                        elif cur_ev == "done" and line.startswith("data:"):
                            break

                await task_a
                assert "approval_required" in b_events
                assert "tool_result" in b_events and "done" in b_events
                assert "tool_result" in a_events and "done" in a_events
                assert (ws / "phone.txt").read_text(encoding="utf-8") == "approved-from-phone"

                # Zero leaked subscriber queues after disconnect
                await asyncio.sleep(0.05)
                assert eb.subscriber_count(sid) == 0
    finally:
        await mc.close()

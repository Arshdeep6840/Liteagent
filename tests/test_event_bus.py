"""Cross-device SessionEventBus SSE fan-out and runtime tool toggling tests."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from liteagent.agent.approvals import ApprovalManager
from liteagent.agent.event_bus import SessionEventBus
from liteagent.agent.mcp_client import MCPClientManager
from liteagent.agent.runtime import AgentRuntime
from liteagent.api import approvals, chat, events, health, sessions, tools
from liteagent.config import Settings, get_settings
from liteagent.db import Database
from tests.test_api_stream import REPO_ROOT, TEST_TOKEN, _live_server


async def test_event_bus_cross_device_sync_and_tool_toggle(tmp_path: Path) -> None:
    async def write_fn(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="write_file",
                    json_args='{"path": "sync.txt", "content": "from-phone"}',
                )
            }
        else:
            yield "Synced!"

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
        db_path=tmp_path / "eb.db",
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
    routers = (
        health.router,
        sessions.router,
        chat.router,
        approvals.router,
        tools.router,
        events.router,
    )
    for r in routers:
        app.include_router(r)

    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    try:
        async with _live_server(app) as base_url:
            async with (
                AsyncClient(base_url=base_url, timeout=15.0) as laptop,
                AsyncClient(base_url=base_url, timeout=15.0) as phone,
            ):
                # Hot-toggle tool off & back on
                t1 = await laptop.patch(
                    "/api/v1/tools",
                    headers=headers,
                    json={"name": "write_file", "enabled": False},
                )
                assert t1.status_code == 200 and t1.json()["enabled"] is False
                t2 = await laptop.patch(
                    "/api/v1/tools",
                    headers=headers,
                    json={"name": "write_file", "enabled": True},
                )
                assert t2.status_code == 200 and t2.json()["enabled"] is True

                sess = (
                    await laptop.post("/api/v1/sessions", headers=headers, json={"title": "Sync"})
                ).json()
                sid = sess["id"]
                phone_events: list[tuple[str, dict[str, Any]]] = []

                async def _phone_listen() -> None:
                    async with phone.stream(
                        "GET",
                        f"/api/v1/sessions/{sid}/events",
                        headers=headers,
                    ) as resp:
                        cur_ev = "message"
                        async for raw in resp.aiter_lines():
                            line = raw.strip()
                            if line.startswith("event:"):
                                cur_ev = line[6:].strip()
                            elif line.startswith("data:"):
                                data = json.loads(line[5:].strip())
                                phone_events.append((cur_ev, data))
                                if cur_ev == "approval_required":
                                    await phone.post(
                                        f"/api/v1/approvals/{data['approval_id']}",
                                        headers=headers,
                                        json={"decision": "approve"},
                                    )
                                elif cur_ev == "done":
                                    break

                sub = asyncio.create_task(_phone_listen())
                while eb.subscriber_count(sid) == 0:  # noqa: ASYNC110
                    await asyncio.sleep(0.01)

                r = await laptop.post(
                    "/api/v1/chat/stream",
                    headers=headers,
                    json={"session_id": sid, "prompt": "Write sync.txt"},
                )
                assert r.status_code == 200
                await sub
                assert any(e[0] == "approval_required" for e in phone_events)
                assert any(e[0] == "done" for e in phone_events)
                assert (ws / "sync.txt").read_text(encoding="utf-8") == "from-phone"
    finally:
        await mc.close()

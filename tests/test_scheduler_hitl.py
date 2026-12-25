"""Phase 4 tests for APScheduler unattended HITL enforcement and watchfiles auto-indexing."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from liteagent.agent.approvals import ApprovalManager
from liteagent.agent.event_bus import SessionEventBus
from liteagent.agent.mcp_client import MCPClientManager
from liteagent.agent.runtime import AgentRuntime
from liteagent.config import Settings
from liteagent.db import Database
from liteagent.rag.embedder import OllamaEmbedder
from liteagent.rag.store import RAGStore
from liteagent.scheduler import ProactiveScheduler
from tests.test_api_stream import REPO_ROOT, TEST_TOKEN


async def test_scheduled_jobs_sql_check_and_unattended_hitl_pause(tmp_path: Path) -> None:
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
        db_path=tmp_path / "sched.db",
        workspace_root=ws,
        mcp_config_path=cfg,
        tier1_require_approval=False,  # Unattended mode still enforces HITL
        approval_timeout_seconds=0.25,
    )
    db = Database(settings.db_path)
    await db.initialize()

    # SQL CHECK(max_tier_auto = 0) rejects non-zero auto tier
    with pytest.raises(sqlite3.IntegrityError):
        await db.create_scheduled_job(
            name="bad",
            cron_expr="0 * * * *",
            prompt="hello",
            max_tier_auto=1,
        )

    async def write_fn(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="write_file",
                    json_args='{"path": "unattended.txt", "content": "blocked"}',
                )
            }
        else:
            yield "Done"

    am = ApprovalManager(db, default_timeout_seconds=0.25)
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
    embedder = OllamaEmbedder(settings.llm_base_url)
    rag_store = RAGStore(settings, db, embedder)
    scheduler = ProactiveScheduler(
        settings=settings,
        db=db,
        runtime=rt,
        rag_store=rag_store,
    )
    await scheduler.start()
    try:
        sess = await db.create_session("Nightly", settings.model)
        job = await scheduler.add_job(
            name="nightly-write",
            cron_expr="0 3 * * *",
            prompt="Write unattended.txt",
            session_id=sess["id"],
        )

        # Subscribe as mobile device to verify approval_required alert arrives
        alerted: list[str] = []

        async def _mobile_watch() -> None:
            async for ev in eb.subscribe(sess["id"]):
                if ev.event:
                    alerted.append(ev.event)
                if ev.event == "done":
                    break

        sub = asyncio.create_task(_mobile_watch())
        while eb.subscriber_count(sess["id"]) == 0:  # noqa: ASYNC110
            await asyncio.sleep(0.01)

        events = await scheduler.run_job_by_id(job)
        await sub
        assert "approval_required" in events
        assert "approval_required" in alerted
        assert not (ws / "unattended.txt").exists()
    finally:
        await scheduler.close()
        await mc.close()
        await embedder.close()

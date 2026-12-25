"""Phase 4 tests for APScheduler unattended HITL enforcement and watchfiles auto-indexing."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from liteagent.agent.approvals import ApprovalManager
from liteagent.agent.event_bus import SessionEventBus
from liteagent.agent.mcp_client import MCPClientManager
from liteagent.agent.runtime import AgentRuntime
from liteagent.api import jobs as jobs_api
from liteagent.config import Settings, get_settings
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
        assert any(
            a["type"] == "unattended_approval_required"
            for a in scheduler.notifications.sent_alerts
        )
    finally:
        await scheduler.close()
        await mc.close()
        await embedder.close()


async def test_jobs_api_auth_cron_crud_trigger_and_watcher_guard(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (ws / "readme.txt").write_text("tier0-content", encoding="utf-8")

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
                    },
                    "sandbox_shell": {
                        "command": "python",
                        "args": [str(REPO_ROOT / "mcp_servers" / "sandbox_shell.py")],
                        "enabled": True,
                        "tool_tiers": {"run_shell_command": 2},
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    settings = Settings(
        api_token=TEST_TOKEN,
        db_path=tmp_path / "jobs.db",
        workspace_root=ws,
        mcp_config_path=cfg,
        tier1_require_approval=False,
        approval_timeout_seconds=0.15,
    )
    db = Database(settings.db_path)
    await db.initialize()

    async def multi_tier_fn(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {0: DeltaToolCall(name="read_file", json_args='{"path": "readme.txt"}')}
        elif len(messages) == 3:
            yield {
                0: DeltaToolCall(
                    name="write_file",
                    json_args='{"path": "blocked.txt", "content": "nope"}',
                )
            }
        elif len(messages) == 5:
            yield {
                0: DeltaToolCall(
                    name="run_shell_command",
                    json_args='{"command": "echo hi"}',
                )
            }
        else:
            yield "Finished unattended check."

    am = ApprovalManager(db, default_timeout_seconds=0.15)
    eb = SessionEventBus()
    mc = MCPClientManager(settings, db, am)
    await mc.initialize()
    rt = AgentRuntime(
        settings,
        db,
        mc,
        event_bus=eb,
        model_factory=lambda _m: FunctionModel(stream_function=multi_tier_fn),
    )
    embedder = OllamaEmbedder(settings.llm_base_url)

    async def _fake_embed(texts: list[str]) -> list[list[float]]:
        return [[0.1] * settings.embedding_dim for _ in texts]

    embedder.embed_texts = _fake_embed  # type: ignore[method-assign]
    rag_store = RAGStore(settings, db, embedder)
    await rag_store.start()

    # Outside workspace watch_dir rejected cleanly
    with pytest.raises(PermissionError):
        ProactiveScheduler(
            settings=settings,
            db=db,
            runtime=rt,
            rag_store=rag_store,
            watch_dirs=[outside],
        )

    scheduler = ProactiveScheduler(
        settings=settings,
        db=db,
        runtime=rt,
        rag_store=rag_store,
        watch_dirs=[ws],
    )
    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings
    app.state.db = db
    app.state.scheduler = scheduler
    app.include_router(jobs_api.router)

    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    await scheduler.start()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            # 401 without auth
            for m, p in [
                ("GET", "/api/v1/jobs"),
                ("POST", "/api/v1/jobs"),
                ("PATCH", "/api/v1/jobs/x"),
                ("DELETE", "/api/v1/jobs/x"),
                ("POST", "/api/v1/jobs/x/run"),
            ]:
                assert (await client.request(m, p, json={})).status_code == 401

            # 422 on invalid cron
            bad_cron = await client.post(
                "/api/v1/jobs",
                headers=headers,
                json={"name": "bad", "cron_expr": "not a cron", "prompt": "hi"},
            )
            assert bad_cron.status_code == 422

            # Create (201) -> List -> Patch -> Run Now (202) -> Delete (204)
            created = await client.post(
                "/api/v1/jobs",
                headers=headers,
                json={"name": "AuditJob", "cron_expr": "0 9 * * *", "prompt": "Run audit"},
            )
            assert created.status_code == 201
            jid = created.json()["id"]
            assert created.json()["next_run_at"] is not None

            listed = (await client.get("/api/v1/jobs", headers=headers)).json()
            assert len(listed) == 1 and listed[0]["id"] == jid

            patched = await client.patch(
                f"/api/v1/jobs/{jid}",
                headers=headers,
                json={"enabled": False},
            )
            assert patched.status_code == 200
            assert patched.json()["enabled"] is False
            assert patched.json()["next_run_at"] is None

            trig = await client.post(f"/api/v1/jobs/{jid}/run", headers=headers)
            assert trig.status_code == 202
            run_id = trig.json()["task_run_id"]
            assert run_id

            # Wait for background job to finish (Tier 0 auto, Tier 1 & Tier 2 paused & timed out)
            for _ in range(100):
                row = await db.get_task_run(run_id)
                if row and row["status"] in {"completed", "failed"}:
                    break
                await asyncio.sleep(0.05)

            audit = await db.list_tool_audit(run_id)
            by_tool = {a["tool_name"]: a["approval_status"] for a in audit}
            assert by_tool.get("read_file") == "auto"
            assert by_tool.get("write_file") == "timeout"
            assert by_tool.get("run_shell_command") == "timeout"
            assert not (ws / "blocked.txt").exists()

            # Watchfiles auto-indexes newly created file inside workspace
            (ws / "auto_watched.md").write_text("# Auto\nWatched content.", encoding="utf-8")
            for _ in range(100):
                docs = await db.list_documents()
                if any(
                    "auto_watched.md" in d["source_path"] and d["status"] == "ready"
                    for d in docs
                ):
                    break
                await asyncio.sleep(0.05)
            docs = await db.list_documents()
            assert any(
                "auto_watched.md" in d["source_path"] and d["status"] == "ready"
                for d in docs
            )

            deleted = await client.delete(f"/api/v1/jobs/{jid}", headers=headers)
            assert deleted.status_code == 204
            assert (await client.delete(f"/api/v1/jobs/{jid}", headers=headers)).status_code == 404
    finally:
        await scheduler.close()
        await rag_store.close()
        await mc.close()
        await embedder.close()

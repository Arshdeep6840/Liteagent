"""Tests for health telemetry, structured logging, and /api/v1/sessions REST API."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from liteagent.api import health, sessions
from liteagent.config import Settings, get_settings
from liteagent.db import Database
from liteagent.logging_config import configure_logging

TEST_TOKEN = "test-bearer-token-with-at-least-32-chars!"


def _build_sessions_app(tmp_path: Path) -> tuple[FastAPI, Settings]:
    ws = tmp_path / "workspace"
    settings = Settings(
        api_token=TEST_TOKEN,
        db_path=tmp_path / "data" / "liteagent.db",
        workspace_root=ws,
        mcp_config_path=tmp_path / "mcp_servers.json",
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(
            log_path=settings.db_path.parent / "liteagent.log",
            api_token=settings.api_token.get_secret_value(),
        )
        settings.workspace_root.mkdir(parents=True, exist_ok=True)
        db = Database(db_path=settings.db_path)
        journal_mode = await db.init_schema()
        app.state.settings = settings
        app.state.db = db
        app.state.journal_mode = journal_mode
        yield

    app = FastAPI(lifespan=lifespan)
    app.dependency_overrides[get_settings] = lambda: settings
    app.include_router(health.router)
    app.include_router(sessions.router)
    return app, settings


async def test_health_unauthenticated_and_logging_redacts_token(tmp_path: Path) -> None:
    app, settings = _build_sessions_app(tmp_path)

    async with app.router.lifespan_context(app):
        logger = logging.getLogger("liteagent.test")
        logger.info("Auth header Bearer %s and raw %s", TEST_TOKEN, TEST_TOKEN)

        with patch("liteagent.api.health._probe_llm", new=AsyncMock(return_value=True)):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://127.0.0.1:8000",
            ) as client:
                resp = await client.get("/api/v1/health")
                assert resp.status_code == 200
                data = resp.json()
                assert data["status"] == "ok"
                assert data["active_model"] == settings.model
                assert data["llm_reachable"] is True
                assert 0.0 < data["rss_mb"] < 300.0
                assert data["active_mcp_servers"] == 0

        log_file = settings.db_path.parent / "liteagent.log"
        assert log_file.is_file()
        log_text = log_file.read_text(encoding="utf-8")
        assert TEST_TOKEN not in log_text
        last_line = json.loads(log_text.strip().splitlines()[-1])
        assert "[REDACTED]" in last_line["message"]


async def test_sessions_auth_required_on_all_routes(tmp_path: Path) -> None:
    app, _ = _build_sessions_app(tmp_path)
    bad_headers = {"Authorization": "Bearer wrong-token"}

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            for method, path in [
                ("GET", "/api/v1/sessions"),
                ("POST", "/api/v1/sessions"),
                ("GET", "/api/v1/sessions/unknown/messages"),
                ("DELETE", "/api/v1/sessions/unknown"),
            ]:
                no_auth = await client.request(method, path, json={"title": "x"})
                assert no_auth.status_code == 401

                wrong_auth = await client.request(
                    method,
                    path,
                    headers=bad_headers,
                    json={"title": "x"},
                )
                assert wrong_auth.status_code == 401


async def test_sessions_crud_pagination_traces_and_cascade_delete(tmp_path: Path) -> None:
    app, _ = _build_sessions_app(tmp_path)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with app.router.lifespan_context(app):
        db: Database = app.state.db
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            # Create two sessions
            r1 = await client.post("/api/v1/sessions", headers=headers, json={"title": "First"})
            assert r1.status_code == 201
            s1 = r1.json()["id"]

            r2 = await client.post("/api/v1/sessions", headers=headers, json={"title": "Second"})
            assert r2.status_code == 201
            s2 = r2.json()["id"]

            # Paginated list ordered by updated_at DESC
            listed = (await client.get("/api/v1/sessions?limit=1&offset=0", headers=headers)).json()
            assert len(listed) == 1
            assert listed[0]["id"] == s2

            listed2_resp = await client.get(
                "/api/v1/sessions?limit=1&offset=1",
                headers=headers,
            )
            listed2 = listed2_resp.json()
            assert len(listed2) == 1
            assert listed2[0]["id"] == s1

            # Unknown session -> 404
            missing_msgs = await client.get("/api/v1/sessions/nope/messages", headers=headers)
            assert missing_msgs.status_code == 404
            missing_del = await client.delete("/api/v1/sessions/nope", headers=headers)
            assert missing_del.status_code == 404

            # Populate messages + task_run + tool_audit_log for s1
            await db.add_message(s1, "user", "msg-1")
            await db.add_message(s1, "assistant", "msg-2")
            await db.add_message(s1, "user", "msg-3")
            run_id = await db.create_task_run(s1, status="completed")
            await db.log_tool_audit(
                task_run_id=run_id,
                tool_name="read_file",
                risk_tier=0,
                args_json='{"path":"a.txt"}',
                approval_status="auto",
                output_preview="ok",
                duration_ms=5,
            )

            # Paginated messages + tool traces
            page1 = await client.get(
                f"/api/v1/sessions/{s1}/messages?limit=2&offset=0",
                headers=headers,
            )
            assert page1.status_code == 200
            body1 = page1.json()
            assert [m["content"] for m in body1["messages"]] == ["msg-1", "msg-2"]
            assert len(body1["tool_traces"]) == 1
            assert body1["tool_traces"][0]["tool_name"] == "read_file"

            page2 = await client.get(
                f"/api/v1/sessions/{s1}/messages?limit=2&offset=2",
                headers=headers,
            )
            assert page2.status_code == 200
            assert [m["content"] for m in page2.json()["messages"]] == ["msg-3"]

            # Delete s1 -> 204 and cascades to messages, task_runs, and tool_audit_log
            deleted = await client.delete(f"/api/v1/sessions/{s1}", headers=headers)
            assert deleted.status_code == 204
            assert await db.get_session(s1) is None
            assert await db.get_messages(s1) == []
            assert await db.get_session_tool_traces(s1) == []

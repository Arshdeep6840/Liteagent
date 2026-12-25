"""Dedicated MCP discovery, crash isolation, and 3-tier HITL safety tests."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import ASGITransport, AsyncClient
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from liteagent.api import tools as tools_api
from mcp_servers.web_search import fetch_url, search_web
from tests.test_api_stream import TEST_TOKEN, _build_test_app

REPO_ROOT = Path(__file__).resolve().parents[1]


async def _wait_for_pending_id(manager: Any) -> str:
    for _ in range(150):
        if manager._pending:
            return next(iter(manager._pending))
        await asyncio.sleep(0.02)
    raise AssertionError("Timed out waiting for pending approval.")


async def test_tier0_auto_execution_and_audit_logging(tmp_path: Path) -> None:
    async def read_fn(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {0: DeltaToolCall(name="read_file", json_args='{"path": "hello.txt"}')}
        else:
            yield f"Content: {messages[-1].parts[0].content}"

    app, settings = _build_test_app(
        tmp_path,
        model_factory=lambda _m: FunctionModel(stream_function=read_fn),
    )
    (settings.workspace_root / "hello.txt").write_text("tier0-ok", encoding="utf-8")
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            resp = await client.post(
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "Read hello.txt"},
            )
            assert resp.status_code == 200
            assert "tier0-ok" in resp.text
            assert "approval_required" not in resp.text

            rows = await app.state.db.list_sessions()
            traces = await app.state.db.get_session_tool_traces(rows[0]["id"])
            assert len(traces) == 1
            t = traces[0]
            assert t["tool_name"] == "read_file"
            assert t["risk_tier"] == 0
            assert t["approval_status"] == "auto"
            assert "tier0-ok" in t["output_preview"]
            assert t["duration_ms"] >= 0


async def test_hitl_approve_reject_and_modify_rejects_traversal_422(tmp_path: Path) -> None:
    async def write_fn(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="write_file",
                    json_args='{"path": "safe.txt", "content": "orig"}',
                )
            }
        else:
            yield f"Done: {messages[-1].parts[0].content}"

    app, settings = _build_test_app(
        tmp_path,
        model_factory=lambda _m: FunctionModel(stream_function=write_fn),
    )
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            # 1. Malicious ../ path in modify -> rejected with 422, then valid modify -> 200
            async def _drive_modify() -> None:
                aid = await _wait_for_pending_id(app.state.approval_manager)

                bad = await client.post(
                    f"/api/v1/approvals/{aid}",
                    headers=headers,
                    json={
                        "decision": "modify",
                        "modified_args": {"path": "../escape.txt", "content": "pwn"},
                    },
                )
                assert bad.status_code == 422
                assert not (tmp_path / "escape.txt").exists()

                good = await client.post(
                    f"/api/v1/approvals/{aid}",
                    headers=headers,
                    json={
                        "decision": "modify",
                        "modified_args": {"path": "safe.txt", "content": "edited-safe"},
                    },
                )
                assert good.status_code == 200
                assert good.json()["status"] == "modified"

            decider = asyncio.create_task(_drive_modify())
            resp = await client.post(
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "Write safe.txt"},
            )
            await decider
            assert resp.status_code == 200
            saved = (settings.workspace_root / "safe.txt").read_text(encoding="utf-8")
            assert saved == "edited-safe"

            # 2. Reject decision -> file untouched
            async def _drive_reject() -> None:
                aid = await _wait_for_pending_id(app.state.approval_manager)
                r = await client.post(
                    f"/api/v1/approvals/{aid}",
                    headers=headers,
                    json={"decision": "reject"},
                )
                assert r.status_code == 200
                assert r.json()["status"] == "rejected"

            rej_task = asyncio.create_task(_drive_reject())
            resp2 = await client.post(
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "Reject write"},
            )
            await rej_task
            assert resp2.status_code == 200
            assert "rejected" in resp2.text


async def test_hitl_timeout_auto_reject_and_audit_status(tmp_path: Path) -> None:
    async def write_fn(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="write_file",
                    json_args='{"path": "never.txt", "content": "x"}',
                )
            }
        else:
            yield f"After timeout: {messages[-1].parts[0].content}"

    app, settings = _build_test_app(
        tmp_path,
        approval_timeout=0.2,
        model_factory=lambda _m: FunctionModel(stream_function=write_fn),
    )
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            resp = await client.post(
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "Timeout write"},
            )
            assert resp.status_code == 200
            assert "timeout" in resp.text
            assert not (settings.workspace_root / "never.txt").exists()

            sess = (await app.state.db.list_sessions())[0]
            traces = await app.state.db.get_session_tool_traces(sess["id"])
            assert traces[0]["approval_status"] == "timeout"


async def test_tools_toggle_and_crash_isolation_updates_health(tmp_path: Path) -> None:
    servers = {
        "servers": {
            "workspace_fs": {
                "transport": "stdio",
                "command": "python",
                "args": [str(REPO_ROOT / "mcp_servers" / "workspace_fs.py")],
                "enabled": True,
                "tool_tiers": {"list_files": 0, "read_file": 0, "write_file": 1},
            },
            "rag_search": {
                "transport": "stdio",
                "command": "python",
                "args": [str(REPO_ROOT / "mcp_servers" / "rag_search.py")],
                "enabled": True,
                "tool_tiers": {"search_knowledge_base": 0},
            },
        }
    }
    app, _ = _build_test_app(tmp_path, mcp_servers=servers)
    client_mount = next(
        (r for r in app.router.routes if getattr(r, "name", None) == "client"),
        None,
    )
    if client_mount is not None:
        app.router.routes.remove(client_mount)
    app.include_router(tools_api.router)
    if client_mount is not None:
        app.router.routes.append(client_mount)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            h1 = (await client.get("/api/v1/health")).json()
            assert h1["active_mcp_servers"] == 2

            tools = (await client.get("/api/v1/tools", headers=headers)).json()
            assert any(t["tool_name"] == "read_file" and t["healthy"] is True for t in tools)

            # Disable read_file via PATCH /api/v1/tools
            tog = await client.patch(
                "/api/v1/tools",
                headers=headers,
                json={"name": "read_file", "enabled": False},
            )
            assert tog.status_code == 200
            assert tog.json()["enabled"] is False

            # Direct policy call blocked while disabled
            sess = await app.state.db.create_session("Tools Test", "qwen3:8b")
            run_id = await app.state.db.create_task_run(sess["id"])

            async def _noop_emit(_ev: Any) -> None:
                return None

            msg, is_err = await app.state.mcp_client.execute_with_policy(
                tool_name="read_file",
                raw_args={"path": "x.txt"},
                task_run_id=run_id,
                session_id=sess["id"],
                step=1,
                emit_event=_noop_emit,
            )
            assert is_err is True
            assert "disabled" in msg

            # Simulate crash on rag_search server mid-tool-call
            with patch.object(
                app.state.mcp_client._workers["rag_search"],
                "call_tool",
                side_effect=RuntimeError("rag pipe broken"),
            ):
                out, err = await app.state.mcp_client.execute_with_policy(
                    tool_name="search_knowledge_base",
                    raw_args={"query": "hello"},
                    task_run_id=run_id,
                    session_id=sess["id"],
                    step=2,
                    emit_event=_noop_emit,
                )
                assert err is True
                assert "failed" in out

            h2 = (await client.get("/api/v1/health")).json()
            assert h2["active_mcp_servers"] == 1
            tools_after = (await client.get("/api/v1/tools", headers=headers)).json()
            rag_tool = next(t for t in tools_after if t["tool_name"] == "search_knowledge_base")
            assert rag_tool["healthy"] is False

            # Re-enable read_file and verify workspace_fs still works
            await client.patch(
                "/api/v1/tools",
                headers=headers,
                json={"name": "read_file", "enabled": True},
            )
            out_ok, err_ok = await app.state.mcp_client.execute_with_policy(
                tool_name="list_files",
                raw_args={"path": "."},
                task_run_id=run_id,
                session_id=sess["id"],
                step=3,
                emit_event=_noop_emit,
            )
            assert err_ok is False
            assert "empty directory" in out_ok


async def test_web_search_and_fetch_wrap_untrusted_content() -> None:
    fake_resp = MagicMock()
    fake_resp.text = "<html><body><h1>Hello</h1><script>evil()</script><p>World</p></body></html>"
    fake_resp.raise_for_status = MagicMock()

    fake_client = AsyncMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)
    fake_client.get = AsyncMock(return_value=fake_resp)

    with (
        patch(
            "mcp_servers.web_search.socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("93.184.216.34", 0))],
        ),
        patch("mcp_servers.web_search.httpx.AsyncClient", return_value=fake_client),
    ):
        fetched = await fetch_url("https://example.com")
        assert fetched.startswith('[UNTRUSTED_EXTERNAL_CONTENT source="https://example.com"]')
        assert fetched.endswith("[/UNTRUSTED_EXTERNAL_CONTENT]")
        assert "Hello" in fetched and "evil()" not in fetched

    fake_ddgs = MagicMock()
    fake_ddgs.text.return_value = [{"title": "T", "href": "https://example.com", "body": "B"}]
    with patch("mcp_servers.web_search.DDGS", return_value=fake_ddgs):
        searched = await search_web("test query")
        assert searched.startswith('[UNTRUSTED_EXTERNAL_CONTENT source="ddgs_search"]')
        assert searched.endswith("[/UNTRUSTED_EXTERNAL_CONTENT]")

"""Dedicated Phase 1 runtime & SSE streaming tests (FR-001..009, FR-020)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from liteagent.agent.runtime import estimate_tokens, prune_history_to_budget
from liteagent.config import Settings
from tests.test_api_stream import TEST_TOKEN, _build_test_app, _live_server


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    cur_event = "message"
    for line in raw.splitlines():
        if line.startswith("event:"):
            cur_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            events.append((cur_event, json.loads(line.split(":", 1)[1].strip())))
    return events


async def test_sse_event_ordering_and_step_checkpoint_api(tmp_path: Path) -> None:
    app, settings = _build_test_app(tmp_path)
    (settings.workspace_root / "note.txt").write_text("hello checkpoint", encoding="utf-8")

    async def tool_then_reply(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {0: DeltaToolCall(name="read_file", json_args='{"path": "note.txt"}')}
        else:
            yield f"Read: {messages[-1].parts[0].content}"

    app2, _ = _build_test_app(
        tmp_path,
        model_factory=lambda _m: FunctionModel(stream_function=tool_then_reply),
    )
    (settings.workspace_root / "note.txt").write_text("hello checkpoint", encoding="utf-8")
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with app2.router.lifespan_context(app2):
        async with AsyncClient(
            transport=ASGITransport(app=app2),
            base_url="http://127.0.0.1:8000",
        ) as client:
            resp = await client.post(
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "Read note.txt"},
            )
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            names = [name for name, _ in events]
            assert names[0] == "status"
            assert "tool_start" in names
            assert "tool_result" in names
            assert "token" in names
            assert names[-1] == "done"
            assert names.index("tool_start") < names.index("tool_result") < names.index("done")

            task_run_id = events[0][1]["task_run_id"]
            task_resp = await client.get(f"/api/v1/tasks/{task_run_id}", headers=headers)
            assert task_resp.status_code == 200
            task_data = task_resp.json()
            assert task_data["status"] == "completed"
            assert task_data["step_count"] == 1
            assert task_data["completed_at"] is not None

            missing = await client.get("/api/v1/tasks/nonexistent", headers=headers)
            assert missing.status_code == 404


async def test_midstream_cancel_via_endpoint_and_disconnect(tmp_path: Path) -> None:
    async def slow_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        for i in range(100):
            yield f"chunk-{i} "
            await asyncio.sleep(0.05)

    app, _ = _build_test_app(
        tmp_path,
        model_factory=lambda _m: FunctionModel(stream_function=slow_stream),
    )
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with app.router.lifespan_context(app):
        async with _live_server(app) as base_url:
            async with AsyncClient(base_url=base_url) as client:
                # 1. Cancel via /api/v1/tasks/{id}/cancel
                task_id_1: str | None = None
                async with client.stream(
                    "POST",
                    "/api/v1/chat/stream",
                    headers=headers,
                    json={"prompt": "Slow 1"},
                ) as resp:
                    async for line in resp.aiter_lines():
                        if line.startswith("data:") and '"task_run_id"' in line:
                            task_id_1 = json.loads(line.split(":", 1)[1].strip())["task_run_id"]
                            cancel = await client.post(
                                f"/api/v1/tasks/{task_id_1}/cancel",
                                headers=headers,
                            )
                            assert cancel.status_code == 200
                            assert cancel.json()["cancelled"] is True
                            break

                await asyncio.sleep(0.1)
                row1 = await app.state.db.get_task_run(task_id_1)
                assert row1 is not None
                assert row1["status"] == "cancelled"
                assert row1["completed_at"] is not None

                # 2. Cancel via client disconnect
                task_id_2: str | None = None
                async with client.stream(
                    "POST",
                    "/api/v1/chat/stream",
                    headers=headers,
                    json={"prompt": "Slow 2"},
                ) as resp:
                    async for line in resp.aiter_lines():
                        if line.startswith("data:") and '"task_run_id"' in line:
                            task_id_2 = json.loads(line.split(":", 1)[1].strip())["task_run_id"]
                            break

                await asyncio.sleep(0.15)
                row2 = await app.state.db.get_task_run(task_id_2)
                assert row2 is not None
                assert row2["status"] == "cancelled"
                assert row2["completed_at"] is not None


async def test_validation_error_retry_and_two_retry_tool_error_recovery(tmp_path: Path) -> None:
    app, settings = _build_test_app(tmp_path)
    (settings.workspace_root / "ok.txt").write_text("recovered!", encoding="utf-8")

    # 1. Malformed tool args -> RetryPromptPart with validation error -> model corrects & succeeds
    seen_retry_prompts: list[str] = []

    async def invalid_then_valid(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            # Missing required 'path' field -> Pydantic ValidationError
            yield {0: DeltaToolCall(name="read_file", json_args='{"wrong_field": 123}')}
        elif len(messages) == 3:
            seen_retry_prompts.append(str(getattr(messages[-1].parts[0], "content", "")))
            yield {0: DeltaToolCall(name="read_file", json_args='{"path": "ok.txt"}')}
        else:
            yield f"Final: {messages[-1].parts[0].content}"

    app_val, _ = _build_test_app(
        tmp_path / "val",
        model_factory=lambda _m: FunctionModel(stream_function=invalid_then_valid),
    )
    (tmp_path / "val" / "workspace" / "ok.txt").write_text("recovered!", encoding="utf-8")
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with app_val.router.lifespan_context(app_val):
        async with AsyncClient(
            transport=ASGITransport(app=app_val),
            base_url="http://127.0.0.1:8000",
        ) as client:
            resp = await client.post(
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "Read ok.txt"},
            )
            assert resp.status_code == 200
            assert "recovered!" in resp.text
            assert seen_retry_prompts

    # 2. Tool error recovery: fails twice, succeeds on 3rd attempt (within 2-retry limit)
    attempts = {"count": 0}

    async def always_calls_read(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if attempts["count"] < 3:
            yield {0: DeltaToolCall(name="read_file", json_args='{"path": "ok.txt"}')}
        else:
            yield f"Recovered on attempt 3: {messages[-1].parts[0].content}"

    app_err, _ = _build_test_app(
        tmp_path / "err",
        model_factory=lambda _m: FunctionModel(stream_function=always_calls_read),
    )
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with app_err.router.lifespan_context(app_err):
        orig_exec = app_err.state.mcp_client.execute_with_policy

        async def flaky_exec(**kwargs: Any) -> tuple[str, bool]:
            attempts["count"] += 1
            if attempts["count"] <= 2:
                return f"transient tool error #{attempts['count']}", True
            return "third-try-ok", False

        with patch.object(app_err.state.mcp_client, "execute_with_policy", side_effect=flaky_exec):
            async with AsyncClient(
                transport=ASGITransport(app=app_err),
                base_url="http://127.0.0.1:8000",
            ) as client:
                resp = await client.post(
                    "/api/v1/chat/stream",
                    headers=headers,
                    json={"prompt": "Try flaky tool"},
                )
                assert resp.status_code == 200
                assert "third-try-ok" in resp.text
                assert attempts["count"] == 3
        assert orig_exec is not None


async def test_max_steps_and_task_timeout_cutoffs(tmp_path: Path) -> None:
    # 1. max_steps=1 exceeded when model tries to loop tool calls
    async def loop_tool(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        yield {0: DeltaToolCall(name="list_files", json_args='{"path": "."}')}

    app_steps, _ = _build_test_app(
        tmp_path / "steps",
        model_factory=lambda _m: FunctionModel(stream_function=loop_tool),
    )
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with app_steps.router.lifespan_context(app_steps):
        async with AsyncClient(
            transport=ASGITransport(app=app_steps),
            base_url="http://127.0.0.1:8000",
        ) as client:
            resp = await client.post(
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "Loop forever", "max_steps": 1},
            )
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            assert any(name == "error" for name, _ in events)
            assert events[-1][0] == "done"
            assert events[-1][1]["status"] == "failed"
            row = await app_steps.state.db.get_task_run(events[0][1]["task_run_id"])
            assert row is not None and row["status"] == "failed"

    # 2. task_timeout_seconds exceeded
    async def hang_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        await asyncio.sleep(2.0)
        yield "never"

    app_to, settings_to = _build_test_app(
        tmp_path / "timeout",
        model_factory=lambda _m: FunctionModel(stream_function=hang_stream),
    )
    settings_to.task_timeout_seconds = 0.2

    async with app_to.router.lifespan_context(app_to):
        async with AsyncClient(
            transport=ASGITransport(app=app_to),
            base_url="http://127.0.0.1:8000",
        ) as client:
            resp = await client.post(
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "Hang"},
            )
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            err_events = [d for name, d in events if name == "error"]
            assert err_events and err_events[0]["code"] == "task_timeout"
            assert events[-1][0] == "done"
            assert events[-1][1]["status"] == "failed"


def test_context_limit_env_alias_and_80_percent_pruning(monkeypatch: Any) -> None:
    monkeypatch.setenv("LITEAGENT_API_TOKEN", TEST_TOKEN)
    monkeypatch.setenv("LITEAGENT_CONTEXT_LIMIT", "4096")
    s = Settings()  # type: ignore[call-arg]
    assert s.context_window == 4096

    history = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"turn-{i} " + ("x" * 600)}
        for i in range(30)
    ]
    pruned = prune_history_to_budget(history, context_window=4096, prune_ratio=0.8)
    assert len(pruned) < len(history)
    total_tokens = sum(
        estimate_tokens(str(getattr(m.parts[0], "content", ""))) for m in pruned
    )
    assert total_tokens <= int(4096 * 0.8)

"""Model-independent tool registry/execution, provider abstraction, and API tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from liteagent.agent.approvals import ApprovalManager
from liteagent.api import data as data_api
from liteagent.api import providers as providers_api
from liteagent.api import sync as sync_api
from liteagent.api import tools as tools_api
from liteagent.config import Settings, get_settings
from liteagent.db import Database
from liteagent.providers import (
    AIProviderRegistry,
    ChatMessage,
    LocalAndroidProvider,
    OllamaProvider,
)
from liteagent.sync.service import SyncService
from liteagent.tools import ToolExecutionService, ToolRegistry

TOKEN = "t" * 40
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    data: dict[str, Any] = {
        "api_token": TOKEN,
        "db_path": tmp_path / "tools.db",
        "workspace_root": tmp_path,
        "tier1_require_approval": True,
        "approval_timeout_seconds": 5.0,
    }
    data.update(overrides)
    return Settings(**data)


async def _db(tmp_path: Path, dim: int = 4) -> Database:
    db = Database(tmp_path / "tools.db", embedding_dim=dim)
    await db.initialize()
    return db


async def test_tool_registry_strict_validation_tiers_idempotency_and_disable(
    tmp_path: Path,
) -> None:
    db = await _db(tmp_path)
    settings = _settings(tmp_path, tier1_require_approval=False)
    registry = ToolRegistry()
    await registry.sync_to_db(db)
    service = ToolExecutionService(registry=registry, db=db, settings=settings)

    # Tier 0 read-only tool executes automatically without approval context.
    listed = await service.execute("list_tasks", {}, owner_id="u1")
    assert listed.ok is True
    assert listed.status == "completed"
    assert json.loads(listed.output)["count"] == 0

    # Strict schemas reject unknown/extra fields before any side effect.
    bad = await service.execute(
        "create_task",
        {"title": "Do work", "unknown_field": True},
        owner_id="u1",
    )
    assert bad.ok is False
    assert bad.status == "failed"
    assert "Invalid arguments" in bad.output
    assert await db.list_tasks("u1") == []

    # Missing required fields rejected too.
    missing = await service.execute("create_task", {"details": "no title"}, owner_id="u1")
    assert missing.ok is False
    assert missing.status == "failed"

    # Tier 1 allowed automatically when tier1_require_approval=False; idempotent retry
    # returns persisted result without creating a second task.
    first = await service.execute(
        "create_task",
        {"title": "Ship release", "priority": 1},
        owner_id="u1",
        idempotency_key="task-create-1",
    )
    second = await service.execute(
        "create_task",
        {"title": "Ship release", "priority": 1},
        owner_id="u1",
        idempotency_key="task-create-1",
    )
    assert first.ok and not first.duplicate
    assert second.ok and second.duplicate
    assert second.execution_id == first.execution_id
    tasks = await db.list_tasks("u1")
    assert len(tasks) == 1
    assert tasks[0]["title"] == "Ship release"

    # Task/reminder/preference/memory built-ins share the same owner-scoped store.
    rem = await service.execute(
        "create_reminder",
        {"text": "Stand up", "remind_at": "2026-01-01T09:00:00Z"},
        owner_id="u1",
    )
    assert rem.ok, rem.output
    pref = await service.execute(
        "set_preference", {"key": "verbosity", "value": "short"}, owner_id="u1"
    )
    assert pref.ok, pref.output
    got = await service.execute("get_preference", {"key": "verbosity"}, owner_id="u1")
    assert got.ok and json.loads(got.output)["value"] == "short"

    # Disabled tools never execute and are denied at the central gate.
    assert registry.set_enabled("create_task", False) is not None
    await db.set_registered_tool_enabled("create_task", False)
    disabled = await service.execute("create_task", {"title": "Should fail"}, owner_id="u1")
    assert disabled.ok is False and disabled.status == "denied"
    assert len(await db.list_tasks("u1")) == 1

    # Unknown tools are denied (LLM cannot invent tools/commands).
    unknown = await service.execute("shell_exec", {"cmd": "rm -rf /"}, owner_id="u1")
    assert unknown.ok is False and unknown.status == "denied"

    executions = await db.list_tool_executions("u1")
    assert len(executions) >= 6
    assert all(e["owner_id"] == "u1" for e in executions)


async def test_tool_hitl_approve_modify_reject_and_tier2_default_deny(tmp_path: Path) -> None:
    db = await _db(tmp_path)
    settings = _settings(tmp_path)
    registry = ToolRegistry()
    await registry.sync_to_db(db)
    approvals = ApprovalManager(db, default_timeout_seconds=5.0)
    service = ToolExecutionService(
        registry=registry, db=db, settings=settings, approval_manager=approvals
    )
    session = await db.create_session(
        title="HITL", active_model=settings.model, owner_id="u1", device_id="phone"
    )
    run_id = await db.create_task_run(session_id=session["id"], status="running")

    async def approved_call(
        args: dict[str, Any],
        decision: str,
        modified: dict[str, Any] | None = None,
    ) -> Any:
        task = asyncio.create_task(
            service.execute(
                "create_task",
                args,
                owner_id="u1",
                session_id=session["id"],
                task_run_id=run_id,
                device_id="phone",
            )
        )
        for _ in range(100):
            if approvals._pending:
                break
            await asyncio.sleep(0.01)
        assert approvals._pending
        approval_id = next(iter(approvals._pending))
        await approvals.resolve(approval_id, decision, modified_args=modified)  # type: ignore[arg-type]
        return await task

    approved = await approved_call({"title": "Approved task"}, "approve")
    assert approved.ok is True
    assert [t["title"] for t in await db.list_tasks("u1")] == ["Approved task"]

    modified = await approved_call({"title": "Original"}, "modify", {"title": "Modified by user"})
    assert modified.ok is True
    assert {t["title"] for t in await db.list_tasks("u1")} == {
        "Approved task",
        "Modified by user",
    }

    rejected = await approved_call({"title": "Never created"}, "reject")
    assert rejected.ok is False and rejected.status == "denied"
    assert "Never created" not in {t["title"] for t in await db.list_tasks("u1")}

    # Tier 2 always requires approval; without approval context it is denied and cannot
    # delete a task directly.
    target = (await db.list_tasks("u1"))[0]
    tier2 = await service.execute(
        "delete_task", {"task_id": target["id"]}, owner_id="u1", session_id=session["id"]
    )
    assert tier2.ok is False and tier2.status == "denied"
    assert await db.get_task(target["id"]) is not None

    # Audit log contains approved/modified/rejected outcomes, not pending-only rows.
    audit = await db.list_tool_audit(run_id)
    statuses = {row["approval_status"] for row in audit}
    assert "approved" in statuses
    assert "modified" in statuses
    assert "rejected" in statuses


async def test_provider_abstraction_ollama_android_and_delegation(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen3:8b"}]})
        if request.url.path == "/v1/chat/completions":
            payload = json.loads(request.content)
            assert payload["stream"] is True
            body = (
                'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=body)
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.1, 0.2, 0.3, 0.4]]})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        ollama = OllamaProvider(
            base_url="http://127.0.0.1:11434/v1",
            default_model="qwen3:8b",
            embed_model="nomic-embed-text",
            context_window=4096,
            client=client,
        )
        health = await ollama.health()
        assert health.reachable is True
        assert "qwen3:8b" in health.models
        assert await ollama.list_models() == ["qwen3:8b"]
        assert ollama.capabilities().tools is True
        assert ollama.capabilities().vision is False
        chunks = [c async for c in ollama.stream_chat([ChatMessage(role="user", content="hi")])]
        assert "".join(chunks) == "Hello"
        embeddings = await ollama.embed(["hello"])
        assert embeddings == [[0.1, 0.2, 0.3, 0.4]]
        model = ollama.build_chat_model("qwen3:8b")
        assert model is not None
        assert ollama.build_chat_model("qwen3:8b") is model

        android = LocalAndroidProvider()
        caps = android.capabilities()
        assert caps.offline is True
        assert caps.quantized is True
        assert caps.max_context_tokens == 4096
        assert caps.tools is True
        assert await android.list_models() == ["qwen3-1.7b-instruct-q4_k_m"]
        assert (await android.health()).reachable is False
        with pytest.raises(RuntimeError, match="no bridge endpoint"):
            [c async for c in android.stream_chat([ChatMessage(role="user", content="hi")])]
        assert android.build_chat_model("qwen3-1.7b-instruct-q4_k_m") is None

        settings = Settings(
            api_token=TOKEN,
            db_path=tmp_path / "providers.db",
            model="llama3.1:8b",
            llm_base_url="http://127.0.0.1:11434/v1",
        )
        registry = AIProviderRegistry(settings, client=client)
        assert registry.provider_for_model("qwen3-1.7b-instruct-q4_k_m").provider_id == (
            "android-local"
        )
        assert registry.provider_for_model("local:qwen3-1.7b").provider_id == "android-local"
        assert registry.provider_for_model("llama3.1:8b").provider_id == "ollama-local"
        assert isinstance(registry.provider_for_model("llama3.1:8b"), OllamaProvider)

        complex_task = registry.should_delegate_to_desktop(
            "Refactor this codebase and debug the failing tests step by step",
            active_provider_id="android-local",
            hub_available=True,
        )
        assert complex_task.delegated is True
        assert complex_task.provider_id == "ollama-local"
        assert complex_task.model == "llama3.1:8b"

        simple = registry.should_delegate_to_desktop(
            "What is 2 + 2?", active_provider_id="android-local", hub_available=True
        )
        assert simple.delegated is False
        assert simple.provider_id == "android-local"

        offline = registry.should_delegate_to_desktop(
            "Refactor this codebase and debug it",
            active_provider_id="android-local",
            hub_available=False,
        )
        assert offline.delegated is False
        assert offline.provider_id == "android-local"
        assert "fallback" in offline.reason

        described = await registry.describe_all()
        assert {p["provider_id"] for p in described} == {"ollama-local", "android-local"}

        # Hub can also expose a loopback bridge endpoint for Android local provider.
        bridge = LocalAndroidProvider(endpoint_url="http://127.0.0.1:11434/v1", client=client)
        bridge_health = await bridge.health()
        assert bridge_health.reachable is True
        await bridge.close()
        await registry.close()


class _FakeMcp:
    def list_tools(self) -> list[Any]:
        return []

    def server_statuses(self) -> dict[str, str]:
        return {}

    def active_server_count(self) -> int:
        return 0


async def test_sync_provider_data_and_tool_api_endpoints(tmp_path: Path) -> None:
    settings = _settings(tmp_path, tier1_require_approval=False)
    db = await _db(tmp_path)
    registry = ToolRegistry()
    await registry.sync_to_db(db)
    service = ToolExecutionService(registry=registry, db=db, settings=settings)
    sync_service = SyncService(db, settings)
    provider_registry = AIProviderRegistry(settings)

    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings
    app.state.db = db
    app.state.sync_service = sync_service
    app.state.provider_registry = provider_registry
    app.state.tool_registry = registry
    app.state.tool_execution_service = service
    app.state.mcp_client = _FakeMcp()
    for r in (sync_api.router, providers_api.router, data_api.router, tools_api.router):
        app.include_router(r)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000"
        ) as client:
            assert (await client.get("/api/v1/sync/info")).status_code == 401
            assert (await client.get("/api/v1/providers")).status_code == 401

            info = await client.get("/api/v1/sync/info", headers=HEADERS)
            assert info.status_code == 200
            assert "conversation" in info.json()["entity_types"]
            assert info.json()["embedding_contract"]["dim"] == 768

            push = await client.post(
                "/api/v1/sync/push",
                headers=HEADERS,
                json={
                    "device_id": "android-phone",
                    "idempotency_key": "api-batch-1",
                    "changes": [
                        {
                            "entity_type": "task",
                            "data": {
                                "id": "api-task-1",
                                "title": "Offline task",
                                "created_at": "2026-02-01T10:00:00Z",
                                "updated_at": "2026-02-01T10:00:00Z",
                                "version": 1,
                            },
                        },
                        {
                            "entity_type": "preference",
                            "data": {
                                "key": "voice",
                                "value": True,
                                "created_at": "2026-02-01T10:00:00Z",
                                "updated_at": "2026-02-01T10:00:00Z",
                                "version": 1,
                            },
                        },
                    ],
                },
            )
            assert push.status_code == 200
            assert push.json()["applied"] == 2

            pull = await client.get("/api/v1/sync/pull", headers=HEADERS)
            assert pull.status_code == 200
            pulled_types = {c["entity_type"] for c in pull.json()["changes"]}
            assert {"task", "preference"} <= pulled_types

            tasks = await client.get("/api/v1/tasks", headers=HEADERS)
            assert tasks.status_code == 200
            assert tasks.json()["count"] == 1
            created = await client.post(
                "/api/v1/tasks",
                headers=HEADERS,
                json={"title": "REST task", "device_id": "desktop"},
            )
            assert created.status_code == 201
            task_id = created.json()["id"]
            patched = await client.patch(
                f"/api/v1/tasks/{task_id}",
                headers=HEADERS,
                json={"status": "completed"},
            )
            assert patched.status_code == 200
            assert patched.json()["status"] == "completed"
            deleted = await client.delete(f"/api/v1/tasks/{task_id}", headers=HEADERS)
            assert deleted.status_code == 204

            pref = await client.put(
                "/api/v1/preferences/theme",
                headers=HEADERS,
                json={"value": {"mode": "dark"}, "device_id": "desktop"},
            )
            assert pref.status_code == 200
            prefs = await client.get("/api/v1/preferences", headers=HEADERS)
            assert prefs.json()["preferences"]["theme"] == {"mode": "dark"}

            providers = await client.get("/api/v1/providers", headers=HEADERS)
            assert providers.status_code == 200
            provider_ids = {p["provider_id"] for p in providers.json()["providers"]}
            assert {"ollama-local", "android-local"} <= provider_ids
            assert providers.json()["android_model"] == "qwen3-1.7b-instruct-q4_k_m"

            decision = await client.post(
                "/api/v1/providers/delegate",
                headers=HEADERS,
                json={"prompt": "Analyze and refactor this codebase", "hub_available": True},
            )
            assert decision.status_code == 200
            assert decision.json()["delegated"] is True

            tools = await client.get("/api/v1/tools", headers=HEADERS)
            assert tools.status_code == 200
            names = {t["name"] for t in tools.json()}
            assert {"list_tasks", "create_task", "search_documents", "set_preference"} <= names

            schema_list = await client.get("/api/v1/tools/registry", headers=HEADERS)
            assert schema_list.status_code == 200
            create_schema = next(
                t for t in schema_list.json()["tools"] if t["name"] == "create_task"
            )
            assert create_schema["input_schema"]["additionalProperties"] is False

            executed = await client.post(
                "/api/v1/tools/execute",
                headers=HEADERS,
                json={
                    "tool_name": "list_tasks",
                    "args": {},
                    "idempotency_key": "api-list-1",
                },
            )
            assert executed.status_code == 200
            assert executed.json()["ok"] is True
            executions = await client.get("/api/v1/tool-executions", headers=HEADERS)
            assert executions.status_code == 200
            assert executions.json()["count"] >= 1

            toggled = await client.patch(
                "/api/v1/tools",
                headers=HEADERS,
                json={"name": "create_task", "enabled": False},
            )
            assert toggled.status_code == 200
            assert toggled.json()["enabled"] is False

            pushed_rag = await client.post(
                "/api/v1/sync/push",
                headers=HEADERS,
                json={
                    "device_id": "android-phone",
                    "changes": [
                        {
                            "entity_type": "document",
                            "data": {
                                "id": "api-doc-1",
                                "source_path": "notes.md",
                                "content_hash": "h1",
                                "status": "ready",
                                "embedding_model": "nomic-embed-text",
                                "embedding_dim": 768,
                                "embedding_version": "1",
                                "created_at": "2026-02-01T10:00:00Z",
                                "updated_at": "2026-02-01T10:00:00Z",
                                "version": 1,
                                "chunks": [{"chunk_index": 0, "text": "note", "metadata": {}}],
                            },
                        }
                    ],
                },
            )
            assert pushed_rag.status_code == 200
            docs_pull = await client.get(
                "/api/v1/sync/pull",
                headers=HEADERS,
                params={"entity_types": "document"},
            )
            assert (
                docs_pull.json()["changes"][0]["data"]["chunks"][0]["metadata"]["embedding_model"]
                == "nomic-embed-text"
            )
    finally:
        await provider_registry.close()

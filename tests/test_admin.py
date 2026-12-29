"""Security and API tests for LiteAgent Admin Dashboard."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from liteagent.api import admin as admin_api
from liteagent.api import models as models_api
from liteagent.config import Settings, get_settings
from liteagent.db import Database


@pytest.mark.asyncio
async def test_admin_auth_rbac_masking_and_crud(tmp_path: Path) -> None:
    token = "a" * 40
    db_path = tmp_path / "liteagent.db"
    ws_path = tmp_path / "workspace"
    ws_path.mkdir()

    settings = Settings(
        api_token=token,  # type: ignore[arg-type]
        db_path=db_path,
        workspace_root=ws_path,
    )
    db = Database(db_path=db_path)
    await db.init_schema()
    assert await db.get_schema_version() >= 3
    await db.ensure_admin_defaults(
        llm_base_url=settings.llm_base_url,
        default_model=settings.model,
        embedding_model=settings.embedding_model,
    )

    class _FakeMcpClient:
        def server_statuses(self) -> dict[str, str]:
            return {"workspace_fs": "ready"}

        def active_server_count(self) -> int:
            return 1

        def list_tools(self) -> list[object]:
            return []

    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings
    app.state.db = db
    app.state.journal_mode = "wal"
    app.state.schema_version = 3
    app.state.mcp_client = _FakeMcpClient()
    app.state.scheduler = object()
    app.include_router(admin_api.router)

    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        # Unauthenticated must fail with 401
        assert client.get("/api/v1/admin/overview").status_code == 401
        assert client.get("/api/v1/admin/configuration").status_code == 401

        ov = client.get("/api/v1/admin/overview?days=7", headers=headers)
        assert ov.status_code == 200
        assert ov.json()["analytics"]["users_total"] == 1

        # Configuration must never expose API token
        cfg = client.get("/api/v1/admin/configuration", headers=headers)
        assert cfg.status_code == 200
        assert cfg.json()["api_token"] == "<REDACTED>"
        assert token not in cfg.text

        # User CRUD + protect local-owner
        u = client.post(
            "/api/v1/admin/users",
            headers=headers,
            json={"username": "ops1", "display_name": "Ops User", "role": "support"},
        )
        assert u.status_code == 201
        uid = u.json()["id"]
        assert client.delete("/api/v1/admin/users/local-owner", headers=headers).status_code == 400
        upd = client.patch(
            f"/api/v1/admin/users/{uid}",
            headers=headers,
            json={"status": "suspended"},
        )
        assert upd.status_code == 200
        assert upd.json()["status"] == "suspended"
        assert client.delete(f"/api/v1/admin/users/{uid}", headers=headers).status_code == 200

        # Provider secret masking
        raw_secret = "sk-super-secret-value-9876"
        p = client.post(
            "/api/v1/admin/providers",
            headers=headers,
            json={
                "name": "openai-test",
                "provider_type": "openai_compat",
                "base_url": "https://api.openai.com/v1",
                "api_key": raw_secret,
            },
        )
        assert p.status_code == 201
        assert raw_secret not in p.text
        assert p.json()["api_key_masked"] == "****...9876"
        del_p = client.delete(f"/api/v1/admin/providers/{p.json()['id']}", headers=headers)
        assert del_p.status_code == 200

        # Model CRUD
        m = client.post(
            "/api/v1/admin/models",
            headers=headers,
            json={"name": "qwen3:8b", "task_role": "coding"},
        )
        assert m.status_code == 201
        del_m = client.delete(f"/api/v1/admin/models/{m.json()['id']}", headers=headers)
        assert del_m.status_code == 200

        # CSV export & audit log
        csv_r = client.get("/api/v1/admin/analytics/export?days=7", headers=headers)
        assert csv_r.status_code == 200
        assert "total_requests" in csv_r.text

        logs = client.get("/api/v1/admin/audit-logs?limit=20", headers=headers)
        assert logs.status_code == 200
        assert len(logs.json()["admin_logs"]) >= 5


@pytest.mark.asyncio
async def test_admin_username_password_login_and_logout(tmp_path: Path) -> None:
    master_token = "m" * 40
    admin_pass = "Str0ng_Adm1n_Pass!"
    db_path = tmp_path / "liteagent.db"
    ws_path = tmp_path / "workspace"
    ws_path.mkdir()

    settings = Settings(
        api_token=master_token,  # type: ignore[arg-type]
        admin_username="admin",
        admin_password=admin_pass,  # type: ignore[arg-type]
        db_path=db_path,
        workspace_root=ws_path,
    )
    db = Database(db_path=db_path)
    await db.init_schema()
    await db.ensure_admin_defaults(
        llm_base_url=settings.llm_base_url,
        default_model=settings.model,
        embedding_model=settings.embedding_model,
    )

    class _FakeMcpClient:
        def server_statuses(self) -> dict[str, str]:
            return {}

        def active_server_count(self) -> int:
            return 0

        def list_tools(self) -> list[object]:
            return []

    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings
    app.state.db = db
    app.state.mcp_client = _FakeMcpClient()
    app.include_router(admin_api.auth_router)
    app.include_router(admin_api.router)

    with TestClient(app) as client:
        bad = client.post(
            "/api/v1/admin/login",
            json={"username": "admin", "password": "wrong"},
        )
        assert bad.status_code == 401

        good = client.post(
            "/api/v1/admin/login",
            json={"username": "admin", "password": admin_pass},
        )
        assert good.status_code == 200
        sess_tok = good.json()["access_token"]
        assert sess_tok != master_token

        adm_hdr = {"Authorization": f"Bearer {sess_tok}"}
        assert client.get("/api/v1/admin/overview", headers=adm_hdr).status_code == 200
        assert client.post("/api/v1/admin/logout", headers=adm_hdr).status_code == 200
        assert client.get("/api/v1/admin/overview", headers=adm_hdr).status_code == 401


@pytest.mark.asyncio
async def test_admin_provider_key_encryption_and_chat_model_switching(tmp_path: Path) -> None:
    from liteagent.agent.runtime import AgentRuntime
    from liteagent.api.models import invalidate_models_cache

    invalidate_models_cache()
    master_token = "m" * 32
    settings = Settings(
        api_token=master_token,
        db_path=tmp_path / "provider_switch.db",
        workspace_root=tmp_path / "ws",
    )
    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: settings
    db = Database(db_path=settings.db_path)
    await db.init_schema()
    app.state.db = db
    app.state.settings = settings
    app.state.http_client = None
    app.include_router(admin_api.router)
    app.include_router(models_api.router)

    headers = {"Authorization": f"Bearer {master_token}"}
    secret_key = "sk-live-super-secret-provider-key-123456"
    with TestClient(app) as client:
        # 1. Admin creates a remote provider with an API key & base URL
        p_resp = client.post(
            "/api/v1/admin/providers",
            headers=headers,
            json={
                "name": "groq-cloud",
                "provider_type": "groq",
                "base_url": "https://api.groq.com/openai/v1",
                "api_key": secret_key,
            },
        )
        assert p_resp.status_code == 201
        created = p_resp.json()
        pid = created["id"]
        assert created["has_api_key"] is True
        assert secret_key not in p_resp.text
        assert "api_key_encrypted" not in created

        # Stored encrypted at rest (not plaintext)
        raw_row = await db.get_provider_with_secret(pid)
        assert raw_row is not None
        assert raw_row["api_key_encrypted"]
        assert secret_key not in raw_row["api_key_encrypted"]

        # 2. Admin adds a model bound to that provider
        m_resp = client.post(
            "/api/v1/admin/models",
            headers=headers,
            json={
                "name": "llama-3.3-70b-versatile",
                "provider_id": pid,
                "task_role": "general",
            },
        )
        assert m_resp.status_code == 201

        # 3. Chat UI /api/v1/models immediately exposes the model (and never leaks the key)
        list_resp = client.get("/api/v1/models", headers=headers)
        assert list_resp.status_code == 200
        assert secret_key not in list_resp.text
        models = list_resp.json()["models"]
        hit = next((m for m in models if m["id"] == "llama-3.3-70b-versatile"), None)
        assert hit is not None
        assert hit["provider"] == "groq-cloud"
        assert hit["provider_id"] == pid

        # 4. AgentRuntime resolves that model directly to the provider's URL + decrypted key
        runtime = AgentRuntime(settings=settings, db=db, mcp_client=None)  # type: ignore[arg-type]
        ep_url, ep_key, ep_type, ep_label, actual_model = await runtime._resolve_model_endpoint(
            "llama-3.3-70b-versatile"
        )
        assert ep_url == "https://api.groq.com/openai/v1"
        assert ep_key == secret_key
        assert ep_type == "groq"
        assert ep_label == "groq-cloud"
        assert actual_model == "llama-3.3-70b-versatile"

        # 5. Disabling the provider removes it from /api/v1/models immediately
        dis = client.patch(
            f"/api/v1/admin/providers/{pid}",
            headers=headers,
            json={"enabled": False},
        )
        assert dis.status_code == 200
        after = client.get("/api/v1/models", headers=headers).json()["models"]
        assert all(m["id"] != "llama-3.3-70b-versatile" for m in after)

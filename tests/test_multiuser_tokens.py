"""Multi-user personal token isolation, hash-only storage, and RBAC tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from liteagent.api import admin as admin_api
from liteagent.api import sessions as sessions_api
from liteagent.api import tokens as tokens_api
from liteagent.config import Settings, get_settings
from liteagent.db import MIGRATIONS, Database


@pytest.mark.asyncio
async def test_multiuser_token_isolation_hash_storage_and_admin_block(tmp_path: Path) -> None:
    master_token = "m" * 40
    db_path = tmp_path / "liteagent.db"
    ws_path = tmp_path / "workspace"
    ws_path.mkdir()

    settings = Settings(
        api_token=master_token,  # type: ignore[arg-type]
        db_path=db_path,
        workspace_root=ws_path,
    )
    db = Database(db_path=db_path)
    await db.init_schema()
<<<<<<< HEAD
    assert await db.get_schema_version() >= 4
=======
    assert await db.get_schema_version() == len(MIGRATIONS)
>>>>>>> fccd8bce5157d41ea0481f46aa6b138cfc7f10f0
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
    app.include_router(tokens_api.router)
    app.include_router(sessions_api.router)
    app.include_router(admin_api.router)

    with TestClient(app) as client:
        # Two separate users generate their own personal tokens
        r_a = client.post("/api/v1/tokens/generate", json={"label": "Alice"})
        r_b = client.post("/api/v1/tokens/generate", json={"label": "Bob"})
        assert r_a.status_code == 201 and r_b.status_code == 201
        tok_a = r_a.json()["token"]
        tok_b = r_b.json()["token"]
        assert tok_a != tok_b and tok_a.startswith("la_")
        assert "Keep this token secure" in r_a.json()["warning"]

        # Raw token must NEVER appear in the SQLite file on disk
        raw_db_bytes = db_path.read_bytes()
        assert tok_a.encode("utf-8") not in raw_db_bytes
        assert tok_b.encode("utf-8") not in raw_db_bytes

        hdr_a = {"Authorization": f"Bearer {tok_a}"}
        hdr_b = {"Authorization": f"Bearer {tok_b}"}
        hdr_master = {"Authorization": f"Bearer {master_token}"}

        # Identity check
        me_a = client.get("/api/v1/tokens/me", headers=hdr_a).json()
        assert me_a["is_admin"] is False
        assert me_a["auth_kind"] == "user_token"

        # Normal user tokens MUST get 403 on /api/v1/admin/*
        assert client.get("/api/v1/admin/overview", headers=hdr_a).status_code == 403
        assert client.get("/api/v1/admin/overview", headers=hdr_master).status_code == 200

        # Alice creates a session — Bob cannot see, read, or delete it
        s_a = client.post("/api/v1/sessions", headers=hdr_a, json={"title": "Alice Secret Chat"})
        assert s_a.status_code == 201
        sid_a = s_a.json()["id"]

        assert len(client.get("/api/v1/sessions", headers=hdr_a).json()) == 1
        assert client.get("/api/v1/sessions", headers=hdr_b).json() == []
        assert client.get("/api/v1/sessions", headers=hdr_master).json() == []
        assert client.get(f"/api/v1/sessions/{sid_a}/messages", headers=hdr_b).status_code == 404
        assert client.delete(f"/api/v1/sessions/{sid_a}", headers=hdr_b).status_code == 404

        # Alice can revoke her own token; after revoke it returns 401
        assert client.post("/api/v1/tokens/revoke", headers=hdr_a).status_code == 200
        assert client.get("/api/v1/sessions", headers=hdr_a).status_code == 401
        # Master token cannot be revoked via API
        assert client.post("/api/v1/tokens/revoke", headers=hdr_master).status_code == 400

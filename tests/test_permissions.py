"""Tests for centralized per-user Tool Approval & Permission Management System."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from liteagent.agent.approvals import ApprovalManager
from liteagent.agent.mcp_client import MCPClientManager
from liteagent.api import permissions as perm_api
from liteagent.api import tokens as tokens_api
from liteagent.config import Settings, get_settings
from liteagent.control.permission_manager import PermissionManager, categorize_tool
from liteagent.control.permissions import reset_emergency_stop, trigger_emergency_stop
from liteagent.db import Database


async def _make_db(tmp_path: Path) -> Database:
    db = Database(db_path=tmp_path / "liteagent.db")
    await db.initialize()
    return db


async def test_permission_modes_precedence_and_sensitive_safeguard(tmp_path: Path) -> None:
    db = await _make_db(tmp_path)
    pm = PermissionManager(db)
    owner = "user-a"

    # 1. Always Allow executes automatically for normal tools
    await pm.set_tool_permission(owner, "search_web", "always_allow")
    d1 = await pm.evaluate(
        owner_id=owner,
        tool_name="search_web",
        server_name="web_search",
        risk_tier=1,
        args={"query": "python tutorials"},
    )
    assert d1.action == "allow"
    assert d1.source == "tool_override"

    # 2. Ask Me pauses before execution
    await pm.set_tool_permission(owner, "write_file", "ask_me")
    d2 = await pm.evaluate(
        owner_id=owner,
        tool_name="write_file",
        server_name="workspace_fs",
        risk_tier=1,
        args={"path": "notes.txt", "content": "hi"},
    )
    assert d2.action == "ask"

    # 3. Always Reject blocks execution (takes precedence)
    await pm.set_tool_permission(owner, "run_shell_command", "always_reject")
    await pm.set_category_permission(owner, "Terminal Tools", "always_allow")
    d3 = await pm.evaluate(
        owner_id=owner,
        tool_name="run_shell_command",
        server_name="sandbox_shell",
        risk_tier=2,
        args={"command": "echo hi"},
    )
    assert d3.action == "reject"
    assert d3.source == "tool_override"

    # 4. Sensitive operations still escalate to ask_me even when Always Allow is set
    await pm.set_tool_permission(owner, "delete_path", "always_allow")
    d_del = await pm.evaluate(
        owner_id=owner,
        tool_name="delete_path",
        server_name="pc_control",
        risk_tier=2,
        args={"path": "important.docx"},
    )
    assert d_del.action == "ask"
    assert d_del.sensitive_safeguard is True

    await pm.set_tool_permission(owner, "run_terminal_command", "always_allow")
    d_rm = await pm.evaluate(
        owner_id=owner,
        tool_name="run_terminal_command",
        server_name="pc_control",
        risk_tier=2,
        args={"command": "rm -rf /tmp/foo"},
    )
    assert d_rm.action == "ask"
    assert d_rm.sensitive_safeguard is True


async def test_persistence_across_restart_and_user_isolation(tmp_path: Path) -> None:
    db_file = tmp_path / "liteagent.db"
    db1 = Database(db_path=db_file)
    await db1.initialize()
    pm1 = PermissionManager(db1)

    await pm1.set_tool_permission("user-alpha", "search_web", "always_allow")
    await pm1.set_tool_permission("user-beta", "search_web", "always_reject")

    # Simulate Hub restart: fresh Database + PermissionManager pointing at same SQLite DB
    db2 = Database(db_path=db_file)
    await db2.initialize()
    pm2 = PermissionManager(db2)

    alpha = await pm2.evaluate(
        owner_id="user-alpha",
        tool_name="search_web",
        server_name="web_search",
        risk_tier=1,
        args={"query": "ai"},
    )
    beta = await pm2.evaluate(
        owner_id="user-beta",
        tool_name="search_web",
        server_name="web_search",
        risk_tier=1,
        args={"query": "ai"},
    )
    assert alpha.action == "allow"
    assert beta.action == "reject"

    # New conversations keep permissions because they are scoped to owner_id, not session_id
    s1 = await db2.create_session(title="Chat 1", active_model="m", owner_id="user-alpha")
    s2 = await db2.create_session(title="Chat 2", active_model="m", owner_id="user-alpha")
    assert s1["id"] != s2["id"]
    after_new_chat = await pm2.evaluate(
        owner_id="user-alpha",
        tool_name="search_web",
        server_name="web_search",
        risk_tier=1,
        args={"query": "python"},
    )
    assert after_new_chat.action == "allow"


async def test_new_dynamic_mcp_tool_defaults_to_ask_me_and_category_no_overwrite(
    tmp_path: Path,
) -> None:
    db = await _make_db(tmp_path)
    pm = PermissionManager(db)
    owner = "user-new"

    # Unknown newly discovered MCP server tool defaults to Ask Me
    d_new = await pm.evaluate(
        owner_id=owner,
        tool_name="custom_crm_sync",
        server_name="third_party_mcp",
        risk_tier=0,
        args={},
    )
    assert d_new.action == "ask"
    assert d_new.category == "MCP Tools"
    assert categorize_tool("whatsapp_send_message", "whatsapp_bridge") == "WhatsApp and Messaging"

    # Explicit override is NOT overwritten by category default
    await pm.set_tool_permission(owner, "search_web", "always_reject")
    await pm.set_category_permission(owner, "Web Search Tools", "always_allow")

    d_web = await pm.evaluate(
        owner_id=owner,
        tool_name="search_web",
        server_name="web_search",
        risk_tier=1,
        args={"query": "news"},
    )
    d_fetch = await pm.evaluate(
        owner_id=owner,
        tool_name="fetch_url",
        server_name="web_search",
        risk_tier=1,
        args={"url": "https://example.com"},
    )
    assert d_web.action == "reject"
    assert d_web.source == "tool_override"
    assert d_fetch.action == "allow"
    assert d_fetch.source == "category_default"


async def test_disable_all_emergency_stop_and_audit_log(tmp_path: Path) -> None:
    db = await _make_db(tmp_path)
    pm = PermissionManager(db)
    owner = "user-sec"
    await pm.set_tool_permission(owner, "search_web", "always_allow")

    # Disable all tools blocks immediately
    await db.set_user_tools_disabled(owner, True)
    d_dis = await pm.evaluate(
        owner_id=owner,
        tool_name="search_web",
        server_name="web_search",
        risk_tier=1,
        args={"query": "x"},
    )
    assert d_dis.action == "reject"
    assert d_dis.source == "tools_disabled"
    await db.set_user_tools_disabled(owner, False)

    # Emergency stop blocks immediately
    with patch("liteagent.control.permission_manager.is_emergency_stopped", return_value=True):
        d_stop = await pm.evaluate(
            owner_id=owner,
            tool_name="search_web",
            server_name="web_search",
            risk_tier=1,
            args={"query": "x"},
        )
        assert d_stop.action == "reject"
        assert d_stop.source == "emergency_stop"

    # Real sentinel file toggle check
    data_dir = tmp_path / "sentinel_data"
    trigger_emergency_stop(data_dir)
    reset_emergency_stop(data_dir)

    # Audit log recorded permission changes
    audit = await db.list_permission_audit_log(owner)
    assert len(audit) >= 1
    assert audit[0]["action"] == "set_tool_permission"
    assert audit[0]["target"] == "search_web"


async def test_permissions_api_isolation_and_sync(tmp_path: Path) -> None:
    settings = Settings(
        api_token="m" * 32,
        db_path=tmp_path / "api.db",
        workspace_root=tmp_path / "ws",
    )
    settings.workspace_root.mkdir(parents=True, exist_ok=True)
    db = Database(db_path=settings.db_path)
    await db.initialize()
    await db.ensure_admin_defaults(
        llm_base_url=settings.llm_base_url,
        default_model=settings.model,
        embedding_model=settings.embedding_model,
    )
    pm = PermissionManager(db)
    am = ApprovalManager(db=db)
    mcp = MCPClientManager(settings=settings, db=db, approval_manager=am, permission_manager=pm)
    # Seed 2 fake tools into registry
    from pydantic import BaseModel

    from liteagent.agent.mcp_client import ToolSpec

    class _A(BaseModel):
        query: str = ""

    mcp._tools["search_web"] = ToolSpec(
        name="search_web",
        description="web search",
        input_schema={"type": "object"},
        risk_tier=1,
        server_name="web_search",
        args_model=_A,
    )
    mcp._tools["read_file"] = ToolSpec(
        name="read_file",
        description="read file",
        input_schema={"type": "object"},
        risk_tier=0,
        server_name="workspace_fs",
        args_model=_A,
    )

    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings
    app.state.db = db
    app.state.permission_manager = pm
    app.state.approval_manager = am
    app.state.mcp_client = mcp
    app.include_router(tokens_api.router)
    app.include_router(perm_api.router)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        t1 = (await client.post("/api/v1/tokens/generate", json={"label": "u1"})).json()["token"]
        t2 = (await client.post("/api/v1/tokens/generate", json={"label": "u2"})).json()["token"]
        h1 = {"Authorization": f"Bearer {t1}"}
        h2 = {"Authorization": f"Bearer {t2}"}

        # User 1 sets search_web -> always_allow
        r = await client.put(
            "/api/v1/permissions/tools/search_web",
            headers=h1,
            json={"mode": "always_allow"},
        )
        assert r.status_code == 200

        # User 2 still sees default ask_me
        p1 = (await client.get("/api/v1/permissions", headers=h1)).json()
        p2 = (await client.get("/api/v1/permissions", headers=h2)).json()
        t1_web = next(t for t in p1["tools"] if t["name"] == "search_web")
        t2_web = next(t for t in p2["tools"] if t["name"] == "search_web")
        assert t1_web["effective_mode"] == "always_allow"
        assert t2_web["effective_mode"] == "ask_me"

        # Unknown tool rejected with 404
        bad = await client.put(
            "/api/v1/permissions/tools/nonexistent",
            headers=h1,
            json={"mode": "always_allow"},
        )
        assert bad.status_code == 404

        # Export from User 1 and explicitly import to User 2
        exported = (await client.post("/api/v1/permissions/export", headers=h1)).json()
        imp = await client.post("/api/v1/permissions/import", headers=h2, json=exported)
        assert imp.status_code == 200
        assert imp.json()["applied_tools"] == 1
        p2_after = (await client.get("/api/v1/permissions", headers=h2)).json()
        t2_after = next(t for t in p2_after["tools"] if t["name"] == "search_web")
        assert t2_after["effective_mode"] == "always_allow"

        # Revoke all resets User 1's tools to ask_me
        rev = await client.post(
            "/api/v1/permissions/bulk", headers=h1, json={"action": "revoke_all"}
        )
        assert rev.status_code == 200
        p1_rev = (await client.get("/api/v1/permissions", headers=h1)).json()
        assert all(t["effective_mode"] == "ask_me" for t in p1_rev["tools"])

"""Unit and API tests for LiteAgent PC & Mobile Device Control."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from liteagent.api import control as control_api
from liteagent.config import Settings, get_settings
from liteagent.control.permissions import (
    classify_command_risk,
    is_emergency_stopped,
    reset_emergency_stop,
    resolve_allowed_path,
    resolve_allowed_roots,
    trigger_emergency_stop,
)
from liteagent.control.terminal import execute_shell_command
from liteagent.db import Database


def test_allowed_roots_and_path_sandboxing(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    extra = tmp_path / "projects"
    ws.mkdir()
    extra.mkdir()
    roots = resolve_allowed_roots(workspace_root=ws, allowed_roots=[extra])
    assert ws.resolve() in roots
    assert extra.resolve() in roots

    assert resolve_allowed_path("notes.txt", roots, default_root=ws) == (ws / "notes.txt").resolve()
    assert resolve_allowed_path(str(extra / "app.py"), roots) == (extra / "app.py").resolve()

    with pytest.raises(PermissionError):
        resolve_allowed_path(str(tmp_path / "outside.txt"), roots)
    with pytest.raises(PermissionError):
        resolve_allowed_path("../escape.txt", roots, default_root=ws)
    with pytest.raises(PermissionError):
        resolve_allowed_path("bad\x00name.txt", roots, default_root=ws)


def test_classify_command_risk_flags_destructive_patterns() -> None:
    safe = classify_command_risk("echo hello")
    assert safe["risk_tier"] == 2
    assert safe["requires_confirmation"] is True
    assert safe["destructive_signals"] == []

    risky = classify_command_risk("Remove-Item -Recurse -Force ./build")
    assert risky["risk_tier"] == 2
    assert len(risky["destructive_signals"]) >= 1


def test_terminal_exec_and_emergency_stop_sentinel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LITEAGENT_DATA_DIR", str(tmp_path))
    reset_emergency_stop(tmp_path)
    assert is_emergency_stopped(tmp_path) is False

    res = execute_shell_command("echo liteagent_ok", cwd=tmp_path, timeout_seconds=15.0)
    assert res.verified is True
    assert res.exit_code == 0
    assert "liteagent_ok" in res.stdout

    trigger_emergency_stop(tmp_path)
    assert is_emergency_stopped(tmp_path) is True
    blocked = execute_shell_command("echo should_not_run", cwd=tmp_path)
    assert blocked.verified is False
    assert "Emergency stop" in blocked.stderr
    reset_emergency_stop(tmp_path)
    assert is_emergency_stopped(tmp_path) is False


@pytest.mark.asyncio
async def test_control_api_devices_audit_and_emergency_stop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = "t" * 40
    db_path = tmp_path / "liteagent.db"
    ws_path = tmp_path / "workspace"
    ws_path.mkdir()
    monkeypatch.setenv("LITEAGENT_DATA_DIR", str(tmp_path))
    reset_emergency_stop(tmp_path)

    settings = Settings(
        api_token=token,  # type: ignore[arg-type]
        db_path=db_path,
        workspace_root=ws_path,
    )
    db = Database(db_path=db_path)
    await db.init_schema()
    assert await db.get_schema_version() >= 2

    session = await db.create_session(title="Control Test", active_model="qwen3:1.7b")
    task_run_id = await db.create_task_run(session_id=session["id"], status="running")
    await db.log_tool_audit(
        task_run_id=task_run_id,
        tool_name="get_system_status",
        risk_tier=0,
        args_json="{}",
        approval_status="auto",
        output_preview="ok",
        duration_ms=12,
    )

    class _FakeRuntime:
        def cancel_all_tasks(self) -> int:
            return 1

    class _FakeApprovalManager:
        async def reject_all_pending(self) -> int:
            return 0

    class _FakeMcpClient:
        def list_tools(self) -> list[object]:
            return []

        _workers: dict[str, object] = {}

    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings
    app.state.db = db
    app.state.runtime = _FakeRuntime()
    app.state.approval_manager = _FakeApprovalManager()
    app.state.mcp_client = _FakeMcpClient()
    app.include_router(control_api.router)

    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        assert client.get("/api/v1/control/status").status_code == 401
        st = client.get("/api/v1/control/status", headers=headers)
        assert st.status_code == 200
        assert st.json()["emergency_stopped"] is False

        audit = client.get("/api/v1/audit?limit=10", headers=headers)
        assert audit.status_code == 200
        assert len(audit.json()["items"]) == 1
        assert audit.json()["items"][0]["tool_name"] == "get_system_status"

        reg = client.post(
            "/api/v1/devices/register",
            headers=headers,
            json={
                "name": "Pixel Test",
                "platform": "android",
                "capabilities": ["openApp", "openSettings"],
            },
        )
        assert reg.status_code == 200
        dev_id = reg.json()["id"]

        # Registering the same (name, platform) again WITHOUT device_id must NOT duplicate
        reg_dup = client.post(
            "/api/v1/devices/register",
            headers=headers,
            json={"name": "pixel test", "platform": "android", "capabilities": ["openApp"]},
        )
        assert reg_dup.status_code == 200
        assert reg_dup.json()["id"] == dev_id
        devs_list = client.get("/api/v1/devices", headers=headers).json()["devices"]
        assert len(devs_list) == 1

        cmd = client.post(
            f"/api/v1/devices/{dev_id}/commands",
            headers=headers,
            json={
                "action": "openApp",
                "args": {"packageName": "com.android.settings"},
                "risk_tier": 1,
            },
        )
        assert cmd.status_code == 200
        cmd_id = cmd.json()["id"]
        assert cmd.json()["status"] == "pending"

        upd = client.post(
            f"/api/v1/devices/commands/{cmd_id}",
            headers=headers,
            json={"status": "completed", "result": {"ok": True}},
        )
        assert upd.status_code == 200
        assert upd.json()["status"] == "completed"

        stop = client.post("/api/v1/tasks/emergency-stop", headers=headers)
        assert stop.status_code == 200
        assert stop.json()["emergency_stopped"] is True
        assert stop.json()["active_tasks_cancelled"] >= 1

        blocked = client.post(
            f"/api/v1/devices/{dev_id}/commands",
            headers=headers,
            json={"action": "openSettings", "args": {}, "risk_tier": 1},
        )
        assert blocked.status_code == 409

        rst = client.post("/api/v1/tasks/emergency-stop/reset", headers=headers)
        assert rst.status_code == 200
        assert rst.json()["emergency_stopped"] is False

        del_r = client.delete(f"/api/v1/devices/{dev_id}", headers=headers)
        assert del_r.status_code == 200
        assert del_r.json()["deleted"] is True

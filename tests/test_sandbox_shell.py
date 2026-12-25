"""Phase 3 tests for Docker Tier 2 shell sandbox, network isolation, timeout, and HITL."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from mcp_servers.sandbox_shell import build_docker_command, run_shell_command
from tests.test_api_stream import REPO_ROOT, TEST_TOKEN, _build_test_app, _live_server


def test_sandbox_dockerfile_non_root_and_tools() -> None:
    dockerfile = (REPO_ROOT / "docker" / "sandbox.Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.11-slim" in dockerfile
    assert "USER 1000:1000" in dockerfile
    for pkg in ("git", "jq", "ripgrep"):
        assert pkg in dockerfile


def test_build_docker_command_hardened_flags_and_escape_block(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    sub = ws / "app"
    sub.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()

    argv = build_docker_command(
        approved_command="git status",
        workspace_root=ws,
        workdir=sub,
    )
    assert argv[:3] == ["docker", "run", "--rm"]
    for flag in (
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=64",
        "--memory=512m",
        "--memory-swap=512m",
        "--cpus=1.0",
    ):
        assert flag in argv
    assert "/tmp:rw,noexec,nosuid,size=64m" in argv
    assert f"{ws.resolve()}:/workspace:rw" in argv
    assert "/workspace/app" in argv

    with pytest.raises(PermissionError):
        build_docker_command(approved_command="ls", workspace_root=ws, workdir=outside)


async def test_sandbox_shell_network_block_timeout_and_output_cap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("LITEAGENT_WORKSPACE_ROOT", str(ws.resolve()))
    monkeypatch.setenv("LITEAGENT_API_TOKEN", "secret-must-not-leak")

    seen_calls: list[tuple[tuple[Any, ...], dict[str, str]]] = []

    class _FakeProc:
        def __init__(self, stdout: bytes, stderr: bytes, rc: int, delay: float = 0.0) -> None:
            self._stdout = stdout
            self._stderr = stderr
            self.returncode = rc
            self._delay = delay
            self.killed = False

        async def communicate(self) -> tuple[bytes, bytes]:
            if self._delay and not self.killed:
                await asyncio.sleep(self._delay)
            return self._stdout, self._stderr

        def kill(self) -> None:
            self.killed = True
            self.returncode = -9

    async def _fake_net(*argv: Any, **kwargs: Any) -> _FakeProc:
        seen_calls.append((argv, dict(kwargs.get("env") or {})))
        return _FakeProc(stdout=b"X" * 6000, stderr=b"network unreachable", rc=6)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_net)
    res = await run_shell_command("curl https://example.com")
    assert "--network=none" in seen_calls[0][0]
    assert "LITEAGENT_API_TOKEN" not in seen_calls[0][1]
    assert res["exit_code"] == 6
    assert len(res["stdout"]) == 4000

    async def _fake_timeout(*argv: Any, **kwargs: Any) -> _FakeProc:
        seen_calls.append((argv, dict(kwargs.get("env") or {})))
        return _FakeProc(stdout=b"", stderr=b"", rc=0, delay=5.0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_timeout)
    timed = await run_shell_command("sleep 120", timeout_seconds=1.0)
    assert timed["timed_out"] is True
    assert timed["exit_code"] == -9
    assert any(call[0][:3] == ("docker", "rm", "-f") for call in seen_calls)
    assert "[UNTRUSTED_EXTERNAL_CONTENT" in timed["output"]

    async def _missing_docker(*argv: Any, **kwargs: Any) -> Any:
        raise FileNotFoundError("docker not found")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _missing_docker)
    missing = await run_shell_command("ls")
    assert missing["exit_code"] == -1
    assert "unavailable" in missing["stderr"]


async def test_sandbox_shell_mandatory_hitl_gate(tmp_path: Path) -> None:
    async def fn(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {0: DeltaToolCall(name="run_shell_command", json_args='{"command": "ls"}')}
        else:
            yield f"Done: {messages[-1].parts[0].content}"

    cfg = {
        "servers": {
            "sandbox_shell": {
                "command": "python",
                "args": [str(REPO_ROOT / "mcp_servers" / "sandbox_shell.py")],
                "enabled": True,
                "tool_tiers": {"run_shell_command": 2},
            }
        }
    }
    app, _ = _build_test_app(
        tmp_path,
        model_factory=lambda _m: FunctionModel(stream_function=fn),
        mcp_servers=cfg,
    )
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    async with _live_server(app) as base_url:
        async with AsyncClient(base_url=base_url, timeout=15.0) as client:
            events: list[tuple[str, dict[str, Any]]] = []
            async with client.stream(
                "POST",
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "Run ls"},
            ) as resp:
                cur_ev = "message"
                async for raw in resp.aiter_lines():
                    line = raw.strip()
                    if line.startswith("event:"):
                        cur_ev = line[6:].strip()
                    elif line.startswith("data:"):
                        data = json.loads(line[5:].strip())
                        events.append((cur_ev, data))
                        if cur_ev == "approval_required":
                            assert data["tool_name"] == "run_shell_command"
                            assert data["risk_tier"] == 2
                            await client.post(
                                f"/api/v1/approvals/{data['approval_id']}",
                                headers=headers,
                                json={"decision": "reject"},
                            )

            done_run = next(e[1]["task_run_id"] for e in events if e[0] == "done")
            audit = await app.state.db.list_tool_audit(done_run)
            assert audit[0]["approval_status"] == "rejected"

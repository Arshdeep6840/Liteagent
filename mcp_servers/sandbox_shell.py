"""Tier 2 Docker shell sandbox MCP server."""

from __future__ import annotations

import asyncio
import contextlib
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

from mcp.server.mcpserver import MCPServer

from liteagent.security import resolve_safe_path

mcp = MCPServer("sandbox_shell")


def _wrap_untrusted(content: str) -> str:
    return (
        '[UNTRUSTED_EXTERNAL_CONTENT source="sandbox_shell"]\n'
        f"{content}\n"
        "[/UNTRUSTED_EXTERNAL_CONTENT]"
    )

DEFAULT_IMAGE = "liteagent-sandbox:latest"
MAX_TIMEOUT_SECONDS = 60.0
MAX_OUTPUT_CHARS = 4000


def _workspace_root() -> Path:
    return Path(os.environ.get("LITEAGENT_WORKSPACE_ROOT", "workspace")).resolve()


def build_docker_command(
    *,
    approved_command: str,
    workspace_root: Path,
    workdir: Path,
    image: str = DEFAULT_IMAGE,
    container_name: str | None = None,
) -> list[str]:
    """Build explicit hardened `docker run --rm` argv without shell=True on host."""
    resolved_root = workspace_root.resolve()
    resolved_workdir = workdir.resolve()
    if not resolved_workdir.is_relative_to(resolved_root):
        raise PermissionError(
            f"Sandbox workdir '{resolved_workdir}' escapes workspace '{resolved_root}'."
        )

    rel = resolved_workdir.relative_to(resolved_root)
    container_wd = "/workspace" if str(rel) == "." else f"/workspace/{rel.as_posix()}"
    cname = container_name or f"liteagent-sbx-{uuid4().hex[:12]}"

    return [
        "docker",
        "run",
        "--rm",
        "--name",
        cname,
        "--network=none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=64m",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=64",
        "--memory=512m",
        "--memory-swap=512m",
        "--cpus=1.0",
        "--user",
        "1000:1000",
        "-v",
        f"{resolved_root}:/workspace:rw",
        "-w",
        container_wd,
        image,
        "/bin/sh",
        "-c",
        approved_command,
    ]


async def _cleanup_container(container_name: str) -> None:
    """Force-remove a timed-out container so no zombie container remains."""
    with contextlib.suppress(Exception):
        rm_proc = await asyncio.create_subprocess_exec(
            "docker",
            "rm",
            "-f",
            container_name,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(rm_proc.communicate(), timeout=5.0)


@mcp.tool()
async def run_shell_command(
    command: str,
    cwd: str = ".",
    timeout_seconds: float = 60.0,
) -> dict[str, Any]:
    """Execute an approved command inside an ephemeral Docker container (Tier 2)."""
    root = _workspace_root()
    workdir = resolve_safe_path(cwd, root)
    if not workdir.is_dir():
        raise NotADirectoryError(f"Working directory not found: {cwd}")

    image = os.environ.get("LITEAGENT_SANDBOX_IMAGE", DEFAULT_IMAGE)
    timeout = max(1.0, min(timeout_seconds, MAX_TIMEOUT_SECONDS))
    max_chars = int(os.environ.get("LITEAGENT_SANDBOX_MAX_OUTPUT_CHARS", str(MAX_OUTPUT_CHARS)))
    container_name = f"liteagent-sbx-{uuid4().hex[:12]}"

    argv = build_docker_command(
        approved_command=command,
        workspace_root=root,
        workdir=workdir,
        image=image,
        container_name=container_name,
    )
    sanitized_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("LITEAGENT_API_TOKEN")
    }

    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            env=sanitized_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except (FileNotFoundError, OSError) as exc:
        err_msg = f"Docker daemon or CLI unavailable: {exc}"
        return {
            "exit_code": -1,
            "timed_out": False,
            "stdout": "",
            "stderr": err_msg,
            "output": _wrap_untrusted(err_msg),
            "sandbox_image": image,
        }

    timed_out = False
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        timed_out = True
        proc.kill()
        await proc.communicate()
        await _cleanup_container(container_name)
        stdout_b = b""
        stderr_b = f"Command timed out after {timeout}s and container was terminated.".encode()

    stdout_text = stdout_b.decode("utf-8", errors="replace")
    stderr_text = stderr_b.decode("utf-8", errors="replace")
    combined = f"{stdout_text}\n{stderr_text}".strip() if stderr_text else stdout_text
    if len(combined) > max_chars:
        notice = "\n...[truncated at 4000 chars]"
        combined = combined[: max(0, max_chars - len(notice))] + notice

    return {
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "stdout": stdout_text[:max_chars],
        "stderr": stderr_text[:max_chars],
        "output": _wrap_untrusted(combined),
        "sandbox_image": image,
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")

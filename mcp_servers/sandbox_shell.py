"""Tier 2 Docker shell sandbox MCP server."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from liteagent.security import resolve_safe_path

mcp = MCPServer("sandbox_shell")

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

    return [
        "docker",
        "run",
        "--rm",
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

    argv = build_docker_command(
        approved_command=command,
        workspace_root=root,
        workdir=workdir,
        image=image,
    )
    sanitized_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("LITEAGENT_API_TOKEN")
    }

    proc = await asyncio.create_subprocess_exec(
        *argv,
        env=sanitized_env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    timed_out = False
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        timed_out = True
        proc.kill()
        stdout_b, stderr_b = await proc.communicate()

    return {
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "stdout": stdout_b.decode("utf-8", errors="replace")[:max_chars],
        "stderr": stderr_b.decode("utf-8", errors="replace")[:max_chars],
        "sandbox_image": image,
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")

"""Sandboxed workspace filesystem MCP server (Tier 0 read/list, Tier 1 write)."""

from __future__ import annotations

import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from liteagent.security import resolve_safe_path

mcp = MCPServer("workspace_fs")


def _workspace_root() -> Path:
    return Path(os.environ.get("LITEAGENT_WORKSPACE_ROOT", "workspace")).resolve()


@mcp.tool()
def list_files(path: str = ".", max_entries: int = 100) -> str:
    """List files and subdirectories inside the workspace (use '.' for root, Tier 0)."""
    normalized = "." if path in {"", "/"} else path
    target = resolve_safe_path(normalized, _workspace_root())
    if not target.is_dir():
        raise NotADirectoryError(f"Directory not found: {path}")
    entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    lines = [
        f"[{'dir ' if e.is_dir() else 'file'}] {e.name}"
        for e in entries[: max(1, min(max_entries, 500))]
    ]
    return "\n".join(lines) if lines else "(empty directory)"


@mcp.tool()
def read_file(path: str, start_line: int = 1, max_lines: int = 200) -> str:
    """Read a line range from a file inside the allowed workspace (Tier 0)."""
    target = resolve_safe_path(path, _workspace_root())
    if not target.is_file():
        raise FileNotFoundError(f"File not found: {path}")
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    start_idx = max(0, start_line - 1)
    end_idx = start_idx + max(1, min(max_lines, 1000))
    selected = lines[start_idx:end_idx]
    numbered = [f"{i + start_idx + 1}: {line}" for i, line in enumerate(selected)]
    return "\n".join(numbered) if numbered else "(empty range)"


@mcp.tool()
def write_file(path: str, content: str, append: bool = False) -> str:
    """Create, overwrite, or append to a file inside the allowed workspace (Tier 1)."""
    target = resolve_safe_path(path, _workspace_root())
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with target.open(mode, encoding="utf-8") as handle:
        handle.write(content)
    return f"Wrote {len(content)} characters to {target.name}."


if __name__ == "__main__":
    mcp.run(transport="stdio")

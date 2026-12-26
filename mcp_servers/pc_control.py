"""Host PC control MCP server: terminal, processes, apps, and allowed-root file ops."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Literal

import psutil
from mcp.server.mcpserver import MCPServer

from liteagent.control.fast_actions import open_url_in_browser, resolve_web_url
from liteagent.control.permissions import (
    classify_command_risk,
    is_emergency_stopped,
    resolve_allowed_path,
    resolve_allowed_roots,
)
from liteagent.control.terminal import execute_shell_command

mcp = MCPServer("pc_control")

_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff", ".heic"})
_ALLOWED_LAUNCH_APPS_WIN: dict[str, list[str]] = {
    "vscode": ["code"],
    "code": ["code"],
    "chrome": ["cmd", "/c", "start", "", "chrome"],
    "edge": ["cmd", "/c", "start", "", "msedge"],
    "explorer": ["explorer.exe"],
    "notepad": ["notepad.exe"],
    "calc": ["calc.exe"],
    "calculator": ["calc.exe"],
    "terminal": ["wt.exe"],
    "powershell": ["powershell.exe"],
    "cmd": ["cmd.exe"],
    "spotify": ["cmd", "/c", "start", "", "spotify:"],
}


def _workspace_root() -> Path:
    return Path(os.environ.get("LITEAGENT_WORKSPACE_ROOT", "workspace")).resolve()


def _allowed_roots() -> list[Path]:
    return resolve_allowed_roots(workspace_root=_workspace_root())


def _safe_path(user_path: str) -> Path:
    return resolve_allowed_path(
        user_path,
        _allowed_roots(),
        default_root=_workspace_root(),
    )


def _check_not_stopped() -> None:
    if is_emergency_stopped():
        raise RuntimeError("Blocked: Emergency stop is currently engaged.")


# --- Terminal Manager ---


@mcp.tool()
def run_terminal_command(
    command: str,
    shell: Literal["auto", "powershell", "cmd", "bash"] = "auto",
    cwd: str = ".",
    timeout_seconds: float = 60.0,
) -> str:
    """Execute a CMD, PowerShell, or Bash command inside an allowed cwd (Tier 2)."""
    _check_not_stopped()
    workdir = _safe_path(cwd)
    if not workdir.is_dir():
        raise NotADirectoryError(f"Working directory not found: {cwd}")
    risk = classify_command_risk(command)
    result = execute_shell_command(
        command,
        shell=shell,
        cwd=workdir,
        timeout_seconds=timeout_seconds,
    )
    prefix = ""
    if risk["destructive_signals"]:
        prefix = f"[RISK_SIGNALS={risk['destructive_signals']}]\n"
    return prefix + result.format_for_agent()


# --- Process & System Monitor ---


@mcp.tool()
def get_system_status() -> str:
    """Report CPU, RAM, disk usage, battery, and configured allowed roots (Tier 0)."""
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage(str(_workspace_root()))
    batt = None
    try:
        b = psutil.sensors_battery()
        if b is not None:
            batt = {"percent": round(b.percent, 1), "plugged_in": bool(b.power_plugged)}
    except Exception:
        batt = None
    payload = {
        "cpu_percent": psutil.cpu_percent(interval=0.1),
        "cpu_count": psutil.cpu_count(logical=True),
        "ram_used_gb": round(vm.used / (1024**3), 2),
        "ram_total_gb": round(vm.total / (1024**3), 2),
        "ram_percent": vm.percent,
        "disk_free_gb": round(disk.free / (1024**3), 2),
        "disk_total_gb": round(disk.total / (1024**3), 2),
        "battery": batt,
        "allowed_roots": [str(r) for r in _allowed_roots()],
    }
    return json.dumps(payload, indent=2)


@mcp.tool()
def list_processes(filter_name: str = "", limit: int = 30) -> str:
    """List running processes sorted by memory usage (Tier 0)."""
    needle = filter_name.strip().lower()
    procs: list[dict[str, object]] = []
    for p in psutil.process_iter(["pid", "name", "memory_info", "status"]):
        try:
            name = str(p.info.get("name") or "")
            if needle and needle not in name.lower():
                continue
            mem = p.info.get("memory_info")
            rss_mb = round((mem.rss if mem else 0) / (1024**2), 1)
            procs.append(
                {
                    "pid": p.info["pid"],
                    "name": name,
                    "rss_mb": rss_mb,
                    "status": str(p.info.get("status") or ""),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    procs.sort(key=lambda item: float(item["rss_mb"]), reverse=True)
    return json.dumps(procs[: max(1, min(limit, 100))], indent=2)


@mcp.tool()
def kill_process(pid: int) -> str:
    """Terminate a running process by PID (Tier 2)."""
    _check_not_stopped()
    if pid <= 0 or pid == os.getpid():
        raise ValueError("Refusing to terminate invalid or self PID.")
    proc = psutil.Process(pid)
    name = proc.name()
    proc.terminate()
    try:
        proc.wait(timeout=3.0)
    except psutil.TimeoutExpired:
        proc.kill()
    return f"Terminated process '{name}' (PID {pid})."


# --- Application Manager ---


@mcp.tool()
def list_windows(filter_title: str = "") -> str:
    """List open desktop application windows (Tier 0)."""
    import pygetwindow as gw

    needle = filter_title.strip().lower()
    items: list[dict[str, object]] = []
    for win in gw.getAllWindows():
        title = (win.title or "").strip()
        if not title:
            continue
        if needle and needle not in title.lower():
            continue
        items.append(
            {
                "title": title[:120],
                "left": win.left,
                "top": win.top,
                "width": win.width,
                "height": win.height,
                "is_active": bool(win.isActive),
                "is_minimized": bool(win.isMinimized),
            }
        )
    return json.dumps(items[:50], indent=2)


@mcp.tool()
def launch_application(name: str, args: str = "") -> str:
    """Launch an app by name, or open web apps like YouTube in default browser (Tier 2)."""
    _check_not_stopped()
    key = name.strip().lower()
    if not key or "\x00" in name:
        raise ValueError("Invalid application name.")

    # Open known web apps (like YouTube) or URLs straight in the PC's default browser.
    web_url = resolve_web_url(name)
    if web_url is not None and not args.strip():
        open_url_in_browser(web_url)
        return f"Opened '{web_url}' in default browser."

    extra = args.split() if args.strip() else []
    if os.name == "nt":
        if key in _ALLOWED_LAUNCH_APPS_WIN:
            cmd = [*_ALLOWED_LAUNCH_APPS_WIN[key], *extra]
        else:
            exe = shutil.which(name.strip())
            if not exe:
                # Fallback: if no desktop binary is found, try opening as a web search/URL?
                # Only open exact known sites/URLs; otherwise let Windows resolve installed app.
                cmd = ["cmd", "/c", "start", "", name.strip(), *extra]
            else:
                cmd = [exe, *extra]
    else:
        exe = shutil.which(name.strip())
        if not exe:
            raise FileNotFoundError(f"Application '{name}' not found on PATH.")
        cmd = [exe, *extra]

    subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )
    return f"Launched application '{name}'."


@mcp.tool()
def focus_window(title_contains: str) -> str:
    """Bring a matching desktop window to the foreground (Tier 1)."""
    _check_not_stopped()
    import pygetwindow as gw

    needle = title_contains.strip().lower()
    matches = [w for w in gw.getAllWindows() if needle in (w.title or "").lower()]
    if not matches:
        raise LookupError(f"No window found matching '{title_contains}'.")
    win = matches[0]
    if win.isMinimized:
        win.restore()
    win.activate()
    return f"Focused window '{win.title}'."


@mcp.tool()
def minimize_window(title_contains: str) -> str:
    """Minimize a matching desktop window (Tier 1)."""
    _check_not_stopped()
    import pygetwindow as gw

    needle = title_contains.strip().lower()
    matches = [w for w in gw.getAllWindows() if needle in (w.title or "").lower()]
    if not matches:
        raise LookupError(f"No window found matching '{title_contains}'.")
    win = matches[0]
    win.minimize()
    return f"Minimized window '{win.title}'."


@mcp.tool()
def close_window(title_contains: str) -> str:
    """Close a matching desktop window (Tier 2)."""
    _check_not_stopped()
    import pygetwindow as gw

    needle = title_contains.strip().lower()
    matches = [w for w in gw.getAllWindows() if needle in (w.title or "").lower()]
    if not matches:
        raise LookupError(f"No window found matching '{title_contains}'.")
    win = matches[0]
    title = win.title
    win.close()
    return f"Requested close for window '{title}'."


# --- Extended File Manager (sandboxed to allowed_roots) ---


@mcp.tool()
def search_files(pattern: str = "*", root: str = ".", max_results: int = 100) -> str:
    """Recursively search files matching a glob pattern inside allowed roots (Tier 0)."""
    base = _safe_path(root)
    if not base.is_dir():
        raise NotADirectoryError(f"Directory not found: {root}")
    limit = max(1, min(max_results, 300))
    matches: list[str] = []
    for p in base.rglob(pattern):
        try:
            if p.is_file():
                matches.append(str(p))
                if len(matches) >= limit:
                    break
        except OSError:
            continue
    return "\n".join(matches) if matches else f"No files matched '{pattern}' under '{base}'."


@mcp.tool()
def find_duplicate_files(
    root: str = ".",
    images_only: bool = False,
    max_files: int = 1000,
) -> str:
    """Find duplicate files (or images) by SHA-256 hash inside allowed roots (Tier 0)."""
    base = _safe_path(root)
    if not base.is_dir():
        raise NotADirectoryError(f"Directory not found: {root}")
    by_size: dict[int, list[Path]] = defaultdict(list)
    scanned = 0
    for p in base.rglob("*"):
        if scanned >= max(1, min(max_files, 5000)):
            break
        try:
            if not p.is_file():
                continue
            if images_only and p.suffix.lower() not in _IMAGE_EXTS:
                continue
            by_size[p.stat().st_size].append(p)
            scanned += 1
        except OSError:
            continue

    by_hash: dict[str, list[str]] = defaultdict(list)
    for size, candidates in by_size.items():
        if size == 0 or len(candidates) < 2:
            continue
        for p in candidates:
            try:
                digest = hashlib.sha256()
                with p.open("rb") as fh:
                    while chunk := fh.read(65536):
                        digest.update(chunk)
                by_hash[digest.hexdigest()].append(str(p))
            except OSError:
                continue

    groups = [paths for paths in by_hash.values() if len(paths) > 1]
    return json.dumps(
        {
            "scanned_files": scanned,
            "duplicate_groups": len(groups),
            "groups": groups[:50],
        },
        indent=2,
    )


@mcp.tool()
def make_directory(path: str) -> str:
    """Create a directory (and parents) inside allowed roots (Tier 1)."""
    _check_not_stopped()
    target = _safe_path(path)
    target.mkdir(parents=True, exist_ok=True)
    return f"Created directory '{target}'."


@mcp.tool()
def copy_path(src: str, dst: str) -> str:
    """Copy a file or directory inside allowed roots (Tier 1)."""
    _check_not_stopped()
    s = _safe_path(src)
    d = _safe_path(dst)
    if not s.exists():
        raise FileNotFoundError(f"Source not found: {src}")
    if s.is_dir():
        shutil.copytree(s, d, dirs_exist_ok=True)
    else:
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(s, d)
    return f"Copied '{s}' to '{d}'."


@mcp.tool()
def move_path(src: str, dst: str) -> str:
    """Move or rename a file or directory inside allowed roots (Tier 1)."""
    _check_not_stopped()
    s = _safe_path(src)
    d = _safe_path(dst)
    if not s.exists():
        raise FileNotFoundError(f"Source not found: {src}")
    d.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(s), str(d))
    return f"Moved '{s}' to '{d}'."


@mcp.tool()
def rename_path(path: str, new_name: str) -> str:
    """Rename a file or directory in place inside allowed roots (Tier 1)."""
    _check_not_stopped()
    if "/" in new_name or "\\" in new_name or ".." in new_name or "\x00" in new_name:
        raise ValueError("new_name must be a plain filename without path separators.")
    s = _safe_path(path)
    if not s.exists():
        raise FileNotFoundError(f"Path not found: {path}")
    target = _safe_path(str(s.parent / new_name))
    s.rename(target)
    return f"Renamed '{s.name}' to '{target.name}'."


@mcp.tool()
def delete_path(path: str) -> str:
    """Delete a file or directory inside allowed roots (Tier 2 - always confirms)."""
    _check_not_stopped()
    target = _safe_path(path)
    roots = _allowed_roots()
    if target in roots:
        raise PermissionError("Refusing to delete an allowed root directory itself.")
    if not target.exists():
        raise FileNotFoundError(f"Path not found: {path}")
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return f"Deleted '{target}'."


if __name__ == "__main__":
    mcp.run(transport="stdio")

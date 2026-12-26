"""Authorized Android ADB Mobile Bridge MCP server (gracefully degrades if no device)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver import MCPServer

from liteagent.control.permissions import (
    is_emergency_stopped,
    resolve_allowed_path,
    resolve_allowed_roots,
)

mcp = MCPServer("mobile_bridge")


def _adb_bin() -> str:
    found = shutil.which("adb")
    if found:
        return found
    for fallback in (
        r"D:\Android\Sdk\platform-tools\adb.exe",
        str(Path.home() / "AppData/Local/Android/Sdk/platform-tools/adb.exe"),
    ):
        if Path(fallback).is_file():
            return fallback
    raise FileNotFoundError("adb not found on PATH or standard Android SDK locations.")


_PLACEHOLDER_SERIALS = frozenset(
    {"", "none", "null", "serial", "device_serial", "your_device_serial", "<serial>"}
)


def _adb_cmd(
    args: list[str],
    serial: str | None = None,
    timeout: float = 20.0,
) -> subprocess.CompletedProcess[bytes]:
    if is_emergency_stopped():
        raise RuntimeError("Blocked: Emergency stop is currently engaged.")
    base = [_adb_bin()]
    clean_serial = (serial or "").strip()
    if clean_serial and clean_serial.lower() not in _PLACEHOLDER_SERIALS:
        base.extend(["-s", clean_serial])
    base.extend(args)
    return subprocess.run(base, capture_output=True, timeout=timeout, shell=False)


def _screenshots_dir() -> Path:
    data_dir = Path(os.environ.get("LITEAGENT_DATA_DIR", "data")).resolve()
    out = data_dir / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    return out


@mcp.tool()
def mobile_list_adb_devices() -> str:
    """List authorized connected Android devices via ADB (Tier 0)."""
    proc = _adb_cmd(["devices", "-l"], timeout=10.0)
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    return out if out else "No ADB devices attached."


@mcp.tool()
def mobile_open_app(package_name: str, serial: str | None = None) -> str:
    """Launch an Android application by package name via ADB (Tier 1)."""
    pkg = package_name.strip()
    if not pkg or any(ch in pkg for ch in " ;&|`$"):
        raise ValueError("Invalid Android package name.")
    proc = _adb_cmd(
        ["shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"],
        serial=serial,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"ADB launch failed: {err}")
    return f"Launched Android app '{pkg}'."


@mcp.tool()
def mobile_capture_screenshot(serial: str | None = None) -> str:
    """Capture a screenshot PNG from a connected Android device via ADB (Tier 1)."""
    proc = _adb_cmd(["exec-out", "screencap", "-p"], serial=serial, timeout=20.0)
    if proc.returncode != 0 or not proc.stdout:
        err = proc.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"ADB screencap failed: {err}")
    ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    out_path = _screenshots_dir() / f"android_{ts}.png"
    out_path.write_bytes(proc.stdout)
    return json.dumps({"path": str(out_path), "bytes": len(proc.stdout)}, indent=2)


@mcp.tool()
def mobile_tap_or_swipe(
    action: Literal["tap", "swipe"],
    x: int,
    y: int,
    end_x: int | None = None,
    end_y: int | None = None,
    duration_ms: int = 300,
    serial: str | None = None,
) -> str:
    """Tap or swipe coordinates on an authorized Android device (Tier 2)."""
    if action == "tap":
        args = ["shell", "input", "tap", str(x), str(y)]
    else:
        ex = end_x if end_x is not None else x
        ey = end_y if end_y is not None else y
        args = [
            "shell",
            "input",
            "swipe",
            str(x),
            str(y),
            str(ex),
            str(ey),
            str(max(50, min(duration_ms, 5000))),
        ]
    proc = _adb_cmd(args, serial=serial)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))
    return f"Executed ADB {action} at ({x}, {y})."


@mcp.tool()
def mobile_send_text(text: str, serial: str | None = None) -> str:
    """Send text input to the focused field on an Android device (Tier 2)."""
    if len(text) > 500:
        raise ValueError("Text exceeds 500-character safety cap.")
    encoded = text.replace(" ", "%s")
    proc = _adb_cmd(["shell", "input", "text", encoded], serial=serial)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))
    return f"Sent {len(text)} characters to Android device."


@mcp.tool()
def mobile_press_key(
    keycode: Literal["HOME", "BACK", "ENTER", "APP_SWITCH", "POWER", "VOLUME_UP", "VOLUME_DOWN"],
    serial: str | None = None,
) -> str:
    """Send a standard Android navigation/hardware key event (Tier 1)."""
    proc = _adb_cmd(["shell", "input", "keyevent", f"KEYCODE_{keycode}"], serial=serial)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))
    return f"Sent KEYCODE_{keycode}."


@mcp.tool()
def mobile_file_transfer(
    direction: Literal["pull", "push"],
    local_path: str,
    remote_path: str,
    serial: str | None = None,
) -> str:
    """Transfer a file between PC allowed roots and an Android device via ADB (Tier 2)."""
    ws = Path(os.environ.get("LITEAGENT_WORKSPACE_ROOT", "workspace")).resolve()
    safe_local = resolve_allowed_path(
        local_path,
        resolve_allowed_roots(workspace_root=ws),
        default_root=ws,
    )
    if "\x00" in remote_path or ".." in remote_path.split("/"):
        raise ValueError("Invalid remote Android path.")
    if direction == "pull":
        safe_local.parent.mkdir(parents=True, exist_ok=True)
        args = ["pull", remote_path, str(safe_local)]
    else:
        if not safe_local.exists():
            raise FileNotFoundError(f"Local file not found: {safe_local}")
        args = ["push", str(safe_local), remote_path]
    proc = _adb_cmd(args, serial=serial, timeout=60.0)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))
    return f"ADB {direction} complete: {safe_local} <-> {remote_path}"


if __name__ == "__main__":
    mcp.run(transport="stdio")

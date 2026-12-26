"""Permission Manager: allowed roots, path sandboxing, command risk, and emergency stop."""

from __future__ import annotations

import json
import os
import re
import threading
from collections.abc import Sequence
from pathlib import Path

from liteagent.security import resolve_safe_path

_emergency_lock = threading.Lock()
_emergency_stopped = False

# Patterns that always warrant explicit Tier 2 confirmation and risk annotation.
_DESTRUCTIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(rm\s+-rf|rmdir\s+/s|remove-item\b.*-recurse|del\s+/[sqf]|format\s+[a-z]:)",
        re.I,
    ),
    re.compile(
        r"\b(shutdown|restart-computer|reboot|poweroff|stop-computer|diskpart|bcdedit)\b",
        re.I,
    ),
    re.compile(
        r"\b(reg\s+(delete|add)|set-executionpolicy|net\s+user|icacls|takeown|chmod\s+777)\b",
        re.I,
    ),
    re.compile(
        r"\b(drop\s+table|truncate\s+table|git\s+push\s+--force|git\s+reset\s+--hard)\b",
        re.I,
    ),
    re.compile(
        r"\b(winget\s+(install|uninstall)|choco\s+(install|uninstall)|"
        r"pip\s+uninstall|npm\s+uninstall)\b",
        re.I,
    ),
    re.compile(r"\b(taskkill|stop-process|kill\s+-9)\b", re.I),
)


def _sentinel_path(data_dir: Path | None = None) -> Path:
    base = Path(data_dir or os.environ.get("LITEAGENT_DATA_DIR", "data")).resolve()
    return base / ".emergency_stop"


def trigger_emergency_stop(data_dir: Path | None = None) -> None:
    """Engage the global emergency stop flag (and cross-process sentinel file)."""
    global _emergency_stopped
    with _emergency_lock:
        _emergency_stopped = True
    try:
        sentinel = _sentinel_path(data_dir)
        sentinel.parent.mkdir(parents=True, exist_ok=True)
        sentinel.write_text("stopped", encoding="utf-8")
    except OSError:
        pass


def reset_emergency_stop(data_dir: Path | None = None) -> None:
    """Clear the global emergency stop flag and sentinel file so normal execution resumes."""
    global _emergency_stopped
    with _emergency_lock:
        _emergency_stopped = False
    try:
        sentinel = _sentinel_path(data_dir)
        if sentinel.exists():
            sentinel.unlink()
    except OSError:
        pass


def is_emergency_stopped(data_dir: Path | None = None) -> bool:
    """Return True when the emergency stop kill-switch is engaged in Hub or child MCP."""
    with _emergency_lock:
        if _emergency_stopped:
            return True
    try:
        return _sentinel_path(data_dir).exists()
    except OSError:
        return False


def resolve_allowed_roots(
    workspace_root: Path | None = None,
    allowed_roots: Sequence[Path | str] | None = None,
) -> list[Path]:
    """Return deduplicated canonical allowed roots (defaults strictly to [workspace_root])."""
    ws = Path(workspace_root or os.environ.get("LITEAGENT_WORKSPACE_ROOT", "workspace")).resolve()
    raw_items: list[Path | str] = []
    if allowed_roots is not None:
        raw_items.extend(allowed_roots)
    else:
        env_val = os.environ.get("LITEAGENT_ALLOWED_ROOTS", "").strip()
        if env_val:
            try:
                parsed = json.loads(env_val)
                if isinstance(parsed, list):
                    raw_items.extend(str(item) for item in parsed if str(item).strip())
                else:
                    raw_items.append(env_val)
            except json.JSONDecodeError:
                raw_items.extend(
                    part.strip()
                    for part in re.split(r"[;,]", env_val)
                    if part.strip()
                )

    roots: list[Path] = []
    for item in [ws, *raw_items]:
        resolved = Path(item).expanduser().resolve(strict=False)
        if resolved not in roots:
            roots.append(resolved)
    return roots


def resolve_allowed_path(
    user_path: str | Path,
    allowed_roots: Sequence[Path],
    *,
    default_root: Path | None = None,
) -> Path:
    """Validate user_path falls inside at least one configured allowed root.

    Delegates canonical checking to `resolve_safe_path` so null bytes, `..` traversal,
    prefix collisions, and symlink escapes are blocked for every root.
    """
    raw_str = str(user_path)
    if "\x00" in raw_str:
        raise PermissionError("Access denied: null byte in path.")
    if not allowed_roots:
        raise PermissionError("Access denied: no allowed roots configured.")

    canonical_roots = [Path(r).resolve(strict=False) for r in allowed_roots]
    candidate = Path(raw_str)

    if not candidate.is_absolute():
        base = Path(default_root).resolve(strict=False) if default_root else canonical_roots[0]
        return resolve_safe_path(raw_str, base)

    last_err: Exception | None = None
    for root in canonical_roots:
        try:
            return resolve_safe_path(candidate, root)
        except PermissionError as exc:
            last_err = exc
    raise PermissionError(
        f"Access denied: '{user_path}' is outside all allowed roots "
        f"({', '.join(str(r) for r in canonical_roots)})."
    ) from last_err


def classify_command_risk(command: str) -> dict[str, object]:
    """Classify a shell command's risk annotations (Tier 2 gate always still applies)."""
    matched: list[str] = []
    for pat in _DESTRUCTIVE_PATTERNS:
        found = pat.search(command)
        if found:
            matched.append(found.group(0))
    return {
        "risk_tier": 2,
        "destructive_signals": matched,
        "requires_confirmation": True,
    }

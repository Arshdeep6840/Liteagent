"""Centralized per-user Tool Approval & Permission Management System."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from liteagent.control.permissions import is_emergency_stopped
from liteagent.db import Database

PermissionMode = Literal["always_allow", "ask_me", "always_reject"]
VALID_MODES: frozenset[str] = frozenset({"always_allow", "ask_me", "always_reject"})

TOOL_CATEGORIES: tuple[str, ...] = (
    "Browser Tools",
    "Web Search Tools",
    "File System Tools",
    "Terminal Tools",
    "Computer Automation",
    "WhatsApp and Messaging",
    "Memory Tools",
    "MCP Tools",
    "Custom Tools",
)

# File-system oriented tools living inside pc_control.
_FS_TOOL_NAMES = frozenset(
    {
        "list_files",
        "read_file",
        "write_file",
        "search_files",
        "find_duplicate_files",
        "make_directory",
        "copy_path",
        "move_path",
        "rename_path",
        "delete_path",
    }
)
_TERMINAL_TOOL_NAMES = frozenset({"run_shell_command", "run_terminal_command"})
_MEMORY_TOOL_NAMES = frozenset(
    {"search_knowledge_base", "memory_search", "memory_add", "memory_delete"}
)
_ALWAYS_SENSITIVE_TOOLS = frozenset(
    {"delete_path", "kill_process", "close_window", "mobile_file_transfer"}
)

_SENSITIVE_SHELL_RE = re.compile(
    r"(?:\brm\s+-[a-z]*r[a-z]*f?\b|\bdel\s+/[fsq]\b|\brmdir\s+/s\b|"
    r"\bformat\s+[a-z]:|\bshutdown\b|\breboot\b|\bsudo\b|\brunas\b|"
    r"\breg\s+(?:add|delete)\b|\bnet\s+(?:user|localgroup)\b|\btaskkill\b|"
    r"\bchmod\s+777\b|\bdiskpart\b|\bbcdedit\b|\bRemove-Item\b.*-Recurse|"
    r"\bStop-Process\b|\bSet-ExecutionPolicy\b|\bpowershell\b.*-enc)",
    re.IGNORECASE,
)
_SENSITIVE_PATH_RE = re.compile(
    r"(?:\.env\b|id_rsa|authorized_keys|credentials\.json|secrets?\.|passwd\b|"
    r"\\windows\\system32|/etc/shadow|/etc/passwd|api[_-]?token)",
    re.IGNORECASE,
)
_MONEY_RE = re.compile(
    r"\b(?:transfer\s+money|bank\s+transfer|wire\s+transfer|send\s+payment|"
    r"checkout|purchase|pay\s+\$?\d+)\b",
    re.IGNORECASE,
)

# Known safe built-in Tier 0 read-only tools default to always_allow (unless overridden).
_KNOWN_SAFE_READONLY_SERVERS = frozenset(
    {
        "workspace_fs",
        "web_search",
        "rag_search",
        "sandbox_shell",
        "pc_control",
        "screen_gui",
        "browser_control",
        "mobile_bridge",
        "whatsapp_bridge",
    }
)


def categorize_tool(tool_name: str, server_name: str) -> str:
    """Map any built-in, MCP, or custom tool into one of the standard categories."""
    srv = (server_name or "").lower()
    name = (tool_name or "").lower()

    if srv == "browser_control" or name.startswith("browser_"):
        return "Browser Tools"
    if srv == "web_search" or name in {"search_web", "search_news", "fetch_url"}:
        return "Web Search Tools"
    if srv == "workspace_fs" or name in _FS_TOOL_NAMES:
        return "File System Tools"
    if srv == "sandbox_shell" or name in _TERMINAL_TOOL_NAMES:
        return "Terminal Tools"
    if srv == "whatsapp_bridge" or name.startswith(("whatsapp_", "sms_", "message_")):
        return "WhatsApp and Messaging"
    if srv == "rag_search" or name in _MEMORY_TOOL_NAMES or "memory" in name:
        return "Memory Tools"
    if srv in {"pc_control", "screen_gui", "mobile_bridge"}:
        return "Computer Automation"
    if srv and srv != "custom":
        return "MCP Tools"
    return "Custom Tools"


def is_sensitive_operation(tool_name: str, args: dict[str, Any]) -> tuple[bool, str]:
    """Detect high-risk operations that require approval even under Always Allow."""
    low = (tool_name or "").lower()
    if low in _ALWAYS_SENSITIVE_TOOLS:
        return True, f"'{tool_name}' performs a destructive or privileged action."

    arg_text = " ".join(str(v) for v in (args or {}).values() if v is not None)
    if low in _TERMINAL_TOOL_NAMES and _SENSITIVE_SHELL_RE.search(arg_text):
        return True, "Command contains destructive or privileged shell operations."
    if _SENSITIVE_PATH_RE.search(arg_text):
        return True, "Arguments reference sensitive credentials, security, or system files."
    if _MONEY_RE.search(arg_text):
        return True, "Arguments appear to involve a financial or payment action."
    return False, ""


def describe_tool_action(
    tool_name: str,
    server_name: str,
    risk_tier: int,
    args: dict[str, Any],
) -> tuple[str, str]:
    """Produce human-readable (target_resource, potential_consequences) for approval UI."""
    a = args or {}
    target = (
        a.get("path")
        or a.get("src")
        or a.get("url")
        or a.get("query")
        or a.get("recipient")
        or a.get("phone")
        or a.get("name")
        or a.get("command")
        or a.get("package_name")
        or server_name
        or "local system"
    )
    target_str = str(target)[:160]

    low = (tool_name or "").lower()
    if "delete" in low:
        consequence = "Permanently deletes or removes the target file/folder."
    elif low in _TERMINAL_TOOL_NAMES:
        consequence = "Executes a command on your computer that can modify files or state."
    elif "whatsapp_send" in low:
        consequence = "Opens WhatsApp with your exact message prepared for this recipient."
    elif "kill" in low or "close_window" in low:
        consequence = "Terminates a running process or closes an application window."
    elif "write" in low or "copy" in low or "move" in low or "rename" in low:
        consequence = "Creates or modifies files on your local filesystem."
    elif "mouse" in low or "keyboard" in low:
        consequence = "Sends real mouse or keyboard input to your active desktop window."
    elif "browser_click" in low or "browser_fill" in low:
        consequence = "Interacts with a live website element or submits form data."
    elif (
        "search_web" in low
        or "search_news" in low
        or "fetch_url" in low
        or "browser_navigate" in low
    ):
        consequence = "Sends a read request to an external website or search engine."
    elif risk_tier == 0:
        consequence = "Read-only inspection with no modification expected."
    else:
        consequence = f"Runs Tier {risk_tier} action on '{target_str}'."
    return target_str, consequence


@dataclass(slots=True)
class PermissionDecision:
    """Resolved backend enforcement result for one tool invocation."""

    action: Literal["allow", "ask", "reject"]
    effective_mode: PermissionMode
    source: Literal[
        "emergency_stop",
        "tools_disabled",
        "tool_override",
        "category_default",
        "system_default",
        "sensitive_safeguard",
        "unattended_safeguard",
    ]
    category: str
    reason: str
    sensitive_safeguard: bool = False
    target_resource: str = ""
    consequences: str = ""


class PermissionManager:
    """Centralized per-user permission store & backend execution gate."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def default_mode_for_tool(self, server_name: str, risk_tier: int) -> PermissionMode:
        """Known safe Tier 0 read tools default to always_allow; all others ask_me."""
        if server_name in _KNOWN_SAFE_READONLY_SERVERS and risk_tier == 0:
            return "always_allow"
        return "ask_me"

    async def evaluate(
        self,
        *,
        owner_id: str,
        tool_name: str,
        server_name: str,
        risk_tier: int,
        args: dict[str, Any],
        unattended: bool = False,
    ) -> PermissionDecision:
        """Enforce permission precedence strictly on the backend."""
        category = categorize_tool(tool_name, server_name)
        target_resource, consequences = describe_tool_action(
            tool_name, server_name, risk_tier, args
        )

        # 1. Global emergency stop overrides everything.
        if is_emergency_stopped():
            return PermissionDecision(
                action="reject",
                effective_mode="always_reject",
                source="emergency_stop",
                category=category,
                reason="Emergency Stop is currently engaged.",
                target_resource=target_resource,
                consequences=consequences,
            )

        # 2. Per-user master kill switch blocks all tools immediately.
        if await self.db.get_user_tools_disabled(owner_id):
            return PermissionDecision(
                action="reject",
                effective_mode="always_reject",
                source="tools_disabled",
                category=category,
                reason="All tool execution is currently disabled in your Permissions settings.",
                target_resource=target_resource,
                consequences=consequences,
            )

        tool_overrides = await self.db.get_tool_permissions(owner_id)
        cat_defaults = await self.db.get_category_permissions(owner_id)

        if tool_name in tool_overrides:
            mode: PermissionMode = tool_overrides[tool_name]  # type: ignore[assignment]
            source: Literal["tool_override", "category_default", "system_default"] = "tool_override"
        elif category in cat_defaults:
            mode = cat_defaults[category]  # type: ignore[assignment]
            source = "category_default"
        else:
            mode = self.default_mode_for_tool(server_name, risk_tier)
            source = "system_default"

        # 3. Always Reject ALWAYS takes highest precedence.
        if mode == "always_reject":
            return PermissionDecision(
                action="reject",
                effective_mode="always_reject",
                source=source,
                category=category,
                reason=(
                    f"Tool '{tool_name}' is blocked by your Always Reject permission "
                    f"({source.replace('_', ' ')})."
                ),
                target_resource=target_resource,
                consequences=consequences,
            )

        # 4. Ask Me pauses and requests explicit user confirmation.
        if mode == "ask_me":
            return PermissionDecision(
                action="ask",
                effective_mode="ask_me",
                source=source,
                category=category,
                reason=f"Tool '{tool_name}' requires your approval ({source.replace('_', ' ')}).",
                target_resource=target_resource,
                consequences=consequences,
            )

        # 5. Always Allow — retain safeguards for sensitive ops & unattended Tier >= 1.
        sensitive, sensitive_reason = is_sensitive_operation(tool_name, args)
        if sensitive:
            return PermissionDecision(
                action="ask",
                effective_mode="always_allow",
                source="sensitive_safeguard",
                category=category,
                reason=f"Sensitive safeguard active: {sensitive_reason}",
                sensitive_safeguard=True,
                target_resource=target_resource,
                consequences=consequences,
            )
        if unattended and risk_tier >= 1:
            return PermissionDecision(
                action="ask",
                effective_mode="always_allow",
                source="unattended_safeguard",
                category=category,
                reason="Unattended background runs require approval for Tier 1+ actions.",
                sensitive_safeguard=True,
                target_resource=target_resource,
                consequences=consequences,
            )

        return PermissionDecision(
            action="allow",
            effective_mode="always_allow",
            source=source,
            category=category,
            reason=f"Allowed by {source.replace('_', ' ')}.",
            target_resource=target_resource,
            consequences=consequences,
        )

    async def set_tool_permission(
        self,
        owner_id: str,
        tool_name: str,
        mode: PermissionMode | None,
    ) -> dict[str, Any]:
        """Set or clear an explicit per-tool permission and record in audit log."""
        existing = await self.db.get_tool_permissions(owner_id)
        old_mode = existing.get(tool_name)
        if mode is None:
            await self.db.delete_tool_permission(owner_id, tool_name)
            await self.db.log_permission_change(
                owner_id=owner_id,
                action="clear_tool_permission",
                target=tool_name,
                old_mode=old_mode,
                new_mode=None,
            )
        else:
            await self.db.set_tool_permission(owner_id, tool_name, mode)
            await self.db.log_permission_change(
                owner_id=owner_id,
                action="set_tool_permission",
                target=tool_name,
                old_mode=old_mode,
                new_mode=mode,
            )
        return {"tool_name": tool_name, "mode": mode, "previous_mode": old_mode}

    async def set_category_permission(
        self,
        owner_id: str,
        category: str,
        mode: PermissionMode,
    ) -> dict[str, Any]:
        """Set category default (never overwrites explicit per-tool overrides)."""
        existing = await self.db.get_category_permissions(owner_id)
        old_mode = existing.get(category)
        await self.db.set_category_permission(owner_id, category, mode)
        await self.db.log_permission_change(
            owner_id=owner_id,
            action="set_category_default",
            target=category,
            old_mode=old_mode,
            new_mode=mode,
        )
        return {"category": category, "mode": mode, "previous_mode": old_mode}

    async def apply_bulk_action(
        self,
        owner_id: str,
        action: Literal["allow_all", "ask_all", "reject_all", "reset_defaults", "revoke_all"],
        tool_names: list[str],
    ) -> dict[str, Any]:
        """Apply a bulk permission operation for this user only and audit-log it."""
        if action in {"reset_defaults", "revoke_all"}:
            await self.db.reset_user_permissions(owner_id)
            if action == "revoke_all":
                # Revoke all: explicitly set every known tool to ask_me so nothing auto-runs.
                for name in tool_names:
                    await self.db.set_tool_permission(owner_id, name, "ask_me")
            await self.db.log_permission_change(
                owner_id=owner_id,
                action=action,
                target=f"{len(tool_names)} tools",
                old_mode=None,
                new_mode="ask_me" if action == "revoke_all" else "default",
            )
            return {"action": action, "count": len(tool_names)}

        mode_map: dict[str, PermissionMode] = {
            "allow_all": "always_allow",
            "ask_all": "ask_me",
            "reject_all": "always_reject",
        }
        target_mode = mode_map[action]
        for name in tool_names:
            await self.db.set_tool_permission(owner_id, name, target_mode)
        await self.db.log_permission_change(
            owner_id=owner_id,
            action=action,
            target=f"{len(tool_names)} tools",
            old_mode=None,
            new_mode=target_mode,
        )
        return {"action": action, "mode": target_mode, "count": len(tool_names)}

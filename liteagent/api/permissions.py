"""Protected /api/v1/permissions endpoints for per-user Tool Approval & Permissions."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from liteagent.admin_events import publish_admin_event
from liteagent.control.permission_manager import (
    TOOL_CATEGORIES,
    PermissionManager,
    PermissionMode,
    categorize_tool,
    is_sensitive_operation,
)
from liteagent.control.permissions import is_emergency_stopped
from liteagent.security import AuthPrincipal, get_current_principal

router = APIRouter(
    prefix="/api/v1/permissions",
    tags=["permissions"],
)


class SetToolPermissionRequest(BaseModel):
    """Set or clear an explicit permission mode for one tool."""

    mode: PermissionMode | None = None


class SetCategoryPermissionRequest(BaseModel):
    """Set a category-level default (does not overwrite explicit tool overrides)."""

    mode: PermissionMode


class BulkPermissionRequest(BaseModel):
    """Apply a bulk permission change scoped strictly to the authenticated caller."""

    action: Literal["allow_all", "ask_all", "reject_all", "reset_defaults", "revoke_all"]


class DisableAllRequest(BaseModel):
    """Toggle per-user master tool disable kill-switch."""

    disabled: bool


class PermissionImportRequest(BaseModel):
    """Explicit opt-in sync payload to import permissions onto another device."""

    tool_permissions: dict[str, PermissionMode] = Field(default_factory=dict)
    category_permissions: dict[str, PermissionMode] = Field(default_factory=dict)


def _get_pm(request: Request) -> PermissionManager:
    pm = getattr(request.app.state, "permission_manager", None)
    if pm is not None:
        return pm
    return request.app.state.mcp_client.permission_manager


@router.get("")
async def get_permissions(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Return all registered tools grouped by category with caller's isolated permissions."""
    db = request.app.state.db
    pm = _get_pm(request)
    owner_id = principal.user_id

    tool_overrides = await db.get_tool_permissions(owner_id)
    cat_defaults = await db.get_category_permissions(owner_id)
    tools_disabled = await db.get_user_tools_disabled(owner_id)
    last_used = await db.get_last_tool_execution_times(owner_id)
    data_dir = request.app.state.settings.db_path.parent.resolve()
    stopped = is_emergency_stopped(data_dir)

    tools_out: list[dict[str, Any]] = []
    for spec in request.app.state.mcp_client.list_tools():
        category = categorize_tool(spec.name, spec.server_name)
        default_mode = pm.default_mode_for_tool(spec.server_name, spec.risk_tier)
        if spec.name in tool_overrides:
            effective = tool_overrides[spec.name]
            source = "tool_override"
        elif category in cat_defaults:
            effective = cat_defaults[category]
            source = "category_default"
        else:
            effective = default_mode
            source = "system_default"
        sensitive, sensitive_reason = is_sensitive_operation(spec.name, {})
        tools_out.append(
            {
                "name": spec.name,
                "description": spec.description,
                "server_name": spec.server_name,
                "category": category,
                "risk_tier": spec.risk_tier,
                "enabled": spec.enabled,
                "available": spec.available,
                "override_mode": tool_overrides.get(spec.name),
                "effective_mode": effective,
                "default_mode": default_mode,
                "source": source,
                "sensitive_safeguard": sensitive,
                "sensitive_reason": sensitive_reason,
                "last_executed_at": last_used.get(spec.name),
            }
        )

    pending = request.app.state.approval_manager.list_pending()
    return {
        "owner_id": owner_id,
        "tools_disabled": tools_disabled,
        "emergency_stopped": stopped,
        "categories": list(TOOL_CATEGORIES),
        "category_defaults": cat_defaults,
        "tools": tools_out,
        "active_pending_count": len(pending),
    }


@router.put("/tools/{tool_name}")
async def set_tool_permission(
    tool_name: str,
    body: SetToolPermissionRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Update or clear the caller's explicit permission for a registered tool."""
    known = {t.name for t in request.app.state.mcp_client.list_tools()}
    if tool_name not in known:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown tool '{tool_name}'.",
        )
    pm = _get_pm(request)
    res = await pm.set_tool_permission(principal.user_id, tool_name, body.mode)
    publish_admin_event("permission_changed", {"tool_name": tool_name, "mode": body.mode})
    return res


@router.put("/categories/{category}")
async def set_category_permission(
    category: str,
    body: SetCategoryPermissionRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Set a category default (never overwrites explicit per-tool overrides)."""
    if category not in TOOL_CATEGORIES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown category '{category}'.",
        )
    pm = _get_pm(request)
    res = await pm.set_category_permission(principal.user_id, category, body.mode)
    publish_admin_event("permission_changed", {"category": category, "mode": body.mode})
    return res


@router.post("/bulk")
async def bulk_update_permissions(
    body: BulkPermissionRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Apply allow_all, ask_all, reject_all, reset_defaults, or revoke_all."""
    tool_names = [t.name for t in request.app.state.mcp_client.list_tools()]
    pm = _get_pm(request)
    res = await pm.apply_bulk_action(principal.user_id, body.action, tool_names)
    publish_admin_event("permission_changed", {"bulk": body.action})
    return res


@router.put("/disable-all")
async def set_disable_all_tools(
    body: DisableAllRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Immediately disable or re-enable all tool execution for the caller."""
    db = request.app.state.db
    prev = await db.get_user_tools_disabled(principal.user_id)
    await db.set_user_tools_disabled(principal.user_id, body.disabled)
    await db.log_permission_change(
        owner_id=principal.user_id,
        action="disable_all_tools" if body.disabled else "enable_all_tools",
        target="all_tools",
        old_mode="disabled" if prev else "enabled",
        new_mode="disabled" if body.disabled else "enabled",
    )
    publish_admin_event("permission_changed", {"tools_disabled": body.disabled})
    return {"tools_disabled": body.disabled}


@router.get("/audit")
async def list_permission_audit(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    """Return recent permission changes scoped strictly to the caller."""
    items = await request.app.state.db.list_permission_audit_log(
        owner_id=principal.user_id,
        limit=limit,
    )
    return {"items": items}


@router.get("/active")
async def get_active_operations(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Return active paused tool approvals and emergency stop state."""
    data_dir = request.app.state.settings.db_path.parent.resolve()
    return {
        "owner_id": principal.user_id,
        "emergency_stopped": is_emergency_stopped(data_dir),
        "tools_disabled": await request.app.state.db.get_user_tools_disabled(principal.user_id),
        "pending_approvals": request.app.state.approval_manager.list_pending(),
    }


@router.post("/export")
async def export_permissions(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Export caller's permissions for explicit cross-device sync."""
    db = request.app.state.db
    return {
        "version": 1,
        "tool_permissions": await db.get_tool_permissions(principal.user_id),
        "category_permissions": await db.get_category_permissions(principal.user_id),
    }


@router.post("/import")
async def import_permissions(
    body: PermissionImportRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Explicitly import valid permissions onto the caller's profile."""
    known = {t.name for t in request.app.state.mcp_client.list_tools()}
    pm = _get_pm(request)
    applied_tools = 0
    for name, mode in body.tool_permissions.items():
        if name in known:
            await pm.set_tool_permission(principal.user_id, name, mode)
            applied_tools += 1
    applied_cats = 0
    for cat, mode in body.category_permissions.items():
        if cat in TOOL_CATEGORIES:
            await pm.set_category_permission(principal.user_id, cat, mode)
            applied_cats += 1
    return {
        "applied_tools": applied_tools,
        "applied_categories": applied_cats,
    }

"""Protected API routes for Emergency Stop, Audit History, and PC/Mobile Device Bridge."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from liteagent.control.permissions import (
    is_emergency_stopped,
    reset_emergency_stop,
    trigger_emergency_stop,
)
from liteagent.security import verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["control"],
    dependencies=[Depends(verify_bearer_token)],
)


class DeviceRegisterRequest(BaseModel):
    """Register or heartbeat a paired PC/mobile device."""

    device_id: str | None = Field(default=None, max_length=120)
    name: str = Field(min_length=1, max_length=120)
    platform: Literal["windows", "linux", "macos", "android", "ios"]
    capabilities: list[str] = Field(default_factory=list, max_length=50)
    status: Literal["online", "offline"] = "online"


class DeviceCommandCreateRequest(BaseModel):
    """Enqueue an authorized action for a remote mobile/PC device."""

    action: str = Field(min_length=1, max_length=120)
    args: dict[str, Any] = Field(default_factory=dict)
    risk_tier: Literal[0, 1, 2] = 1
    session_id: str | None = None


class DeviceCommandUpdateRequest(BaseModel):
    """Report execution result back from a remote mobile/PC device."""

    status: Literal["approved", "running", "completed", "failed", "rejected", "cancelled"]
    result: dict[str, Any] | None = None
    error: str | None = Field(default=None, max_length=2000)


# --- Emergency Stop Kill-Switch ---


@router.get("/control/status")
async def control_status(request: Request) -> dict[str, Any]:
    """Return emergency stop state, host control flag, and configured allowed roots."""
    settings = request.app.state.settings
    data_dir = settings.db_path.parent.resolve()
    return {
        "emergency_stopped": is_emergency_stopped(data_dir),
        "host_control_enabled": settings.host_control_enabled,
        "browser_headless": settings.browser_headless,
        "allowed_roots": [str(p) for p in settings.resolved_allowed_roots],
    }


@router.post("/tasks/emergency-stop")
async def emergency_stop(request: Request) -> dict[str, Any]:
    """Cancel ALL active tasks, reject pending approvals, cancel device commands, and stop tools."""
    settings = request.app.state.settings
    data_dir = settings.db_path.parent.resolve()
    trigger_emergency_stop(data_dir)

    runtime_cancelled = request.app.state.runtime.cancel_all_tasks()
    db_tasks_cancelled = await request.app.state.db.cancel_all_active_task_runs()
    approvals_rejected_mem = await request.app.state.approval_manager.reject_all_pending()
    approvals_rejected_db = await request.app.state.db.reject_all_pending_approvals()
    device_cmds_cancelled = await request.app.state.db.cancel_all_pending_device_commands()

    # Best-effort close of lazy Playwright browser if running.
    mcp_client = request.app.state.mcp_client
    browser_closed = False
    if "browser_close" in {t.name for t in mcp_client.list_tools()}:
        try:
            worker = mcp_client._workers.get("browser_control")
            if worker is not None and worker.status == "ready":
                await worker.call_tool("browser_close", {}, call_timeout=5.0)
                browser_closed = True
        except Exception:
            pass

    from liteagent.admin_events import publish_admin_event

    publish_admin_event("security_changed", {"emergency_stopped": True})
    return {
        "emergency_stopped": True,
        "active_tasks_cancelled": max(runtime_cancelled, db_tasks_cancelled),
        "approvals_rejected": max(approvals_rejected_mem, approvals_rejected_db),
        "device_commands_cancelled": device_cmds_cancelled,
        "browser_closed": browser_closed,
    }


@router.post("/tasks/emergency-stop/reset")
async def emergency_stop_reset(request: Request) -> dict[str, Any]:
    """Clear the emergency stop kill-switch so new tasks and device controls can execute."""
    data_dir = request.app.state.settings.db_path.parent.resolve()
    reset_emergency_stop(data_dir)
    from liteagent.admin_events import publish_admin_event

    publish_admin_event("security_changed", {"emergency_stopped": False})
    return {"emergency_stopped": False}


# --- Audit History ---


@router.get("/audit")
async def list_audit_log(
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    tool_name: str | None = Query(default=None),
    approval_status: str | None = Query(default=None),
) -> dict[str, Any]:
    """Return paginated execution history from SQLite tool_audit_log."""
    items = await request.app.state.db.list_tool_audit_log(
        limit=limit,
        offset=offset,
        tool_name=tool_name,
        approval_status=approval_status,
    )
    return {"items": items, "limit": limit, "offset": offset}


# --- Mobile & Remote Device Bridge ---


@router.post("/devices/register")
async def register_device(
    body: DeviceRegisterRequest,
    request: Request,
) -> dict[str, Any]:
    """Register or refresh heartbeat for an authorized PC/Android/iOS device."""
    return await request.app.state.db.upsert_device(
        device_id=body.device_id,
        name=body.name,
        platform=body.platform,
        capabilities=body.capabilities,
        status=body.status,
    )


@router.get("/devices")
async def list_devices(request: Request) -> dict[str, Any]:
    """List paired PC and mobile devices."""
    devices = await request.app.state.db.list_devices()
    return {"devices": devices}


@router.delete("/devices/{device_id}")
async def delete_device(device_id: str, request: Request) -> dict[str, Any]:
    """Unpair a device and delete its queued commands."""
    deleted = await request.app.state.db.delete_device(device_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device '{device_id}' not found.",
        )
    return {"device_id": device_id, "deleted": True}


@router.post("/devices/{device_id}/commands")
async def enqueue_device_command(
    device_id: str,
    body: DeviceCommandCreateRequest,
    request: Request,
) -> dict[str, Any]:
    """Queue an authorized command for a registered mobile/PC device."""
    data_dir = request.app.state.settings.db_path.parent.resolve()
    if is_emergency_stopped(data_dir):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Emergency stop is engaged; reset before queueing commands.",
        )
    device = await request.app.state.db.get_device(device_id)
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device '{device_id}' not found.",
        )
    # Tier 0 read actions can auto-approve; Tier 1/2 stay pending for confirmation.
    cmd_status = "approved" if body.risk_tier == 0 else "pending"
    return await request.app.state.db.enqueue_device_command(
        device_id=device_id,
        action=body.action,
        args=body.args,
        risk_tier=body.risk_tier,
        session_id=body.session_id,
        status=cmd_status,
    )


@router.get("/devices/{device_id}/commands")
async def list_device_commands(
    device_id: str,
    request: Request,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """List queued/historical commands for a paired device."""
    device = await request.app.state.db.get_device(device_id)
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device '{device_id}' not found.",
        )
    items = await request.app.state.db.list_device_commands(
        device_id,
        status=status_filter,
        limit=limit,
    )
    return {"device_id": device_id, "commands": items}


@router.post("/devices/commands/{command_id}")
async def update_device_command(
    command_id: str,
    body: DeviceCommandUpdateRequest,
    request: Request,
) -> dict[str, Any]:
    """Approve, reject, or report execution result for a queued device command."""
    updated = await request.app.state.db.update_device_command(
        command_id,
        status=body.status,
        result=body.result,
        error=body.error,
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device command '{command_id}' not found.",
        )
    return updated

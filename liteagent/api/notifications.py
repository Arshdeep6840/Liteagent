"""Protected /api/v1/notifications API: persistent inbox, sync, prefs & push devices."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.sse import EventSourceResponse, ServerSentEvent

from liteagent.scheduler.notifications import notification_to_public
from liteagent.schemas import (
    DeliveryRetryResponse,
    NotificationDeviceRegisterRequest,
    NotificationDeviceResponse,
    NotificationDevicesResponse,
    NotificationListResponse,
    NotificationPreferencesResponse,
    NotificationPreferencesUpdate,
    NotificationReadRequest,
    NotificationResponse,
    UnreadCountResponse,
)
from liteagent.security import AuthPrincipal, get_current_principal, verify_bearer_token

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1",
    tags=["notifications"],
    dependencies=[Depends(verify_bearer_token)],
)


def _svc(request: Request) -> Any | None:
    svc = getattr(request.app.state, "notifications", None)
    if svc is None:
        runtime = getattr(request.app.state, "runtime", None)
        svc = getattr(runtime, "notifications", None)
    return svc


def _publish(request: Request, user_id: str, event: str, data: dict[str, Any]) -> None:
    svc = _svc(request)
    if svc is None:
        return
    try:
        svc.publish_to_user(user_id, ServerSentEvent(event=event, data=data))
    except Exception:
        logger.exception("Failed to publish notification sync event (isolated)")


def _device_public(row: dict[str, Any]) -> NotificationDeviceResponse:
    return NotificationDeviceResponse(
        id=str(row["id"]),
        device_key=str(row.get("device_key") or ""),
        device_name=str(row.get("device_name") or ""),
        platform=str(row.get("platform") or "web"),
        push_provider=str(row.get("push_provider") or ""),
        enabled=bool(row.get("enabled", 1)),
        has_push_token=bool(str(row.get("push_token") or "").strip()),
        has_web_subscription=all(
            bool(str(row.get(k) or "").strip())
            for k in ("push_endpoint", "push_p256dh", "push_auth")
        ),
        last_seen_at=str(row.get("last_seen_at") or ""),
        created_at=str(row.get("created_at") or ""),
    )


def _normalize_filter(
    filter_value: str | None,
    category: str | None,
    unread_only: bool,
) -> tuple[bool, str | None]:
    selected_category = category
    only_unread = bool(unread_only)
    raw = (filter_value or "").strip().lower()
    if raw and raw != "all":
        if raw == "unread":
            only_unread = True
        elif raw in {"chat", "chats"}:
            selected_category = "chat"
        elif raw in {"approval", "approvals"}:
            selected_category = "approval"
        elif raw in {"task", "tasks"}:
            selected_category = "task"
        elif raw == "system":
            selected_category = "system"
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported notification filter '{filter_value}'.",
            )
    if selected_category is not None:
        selected_category = selected_category.strip().lower()
        if selected_category in {"approvals"}:
            selected_category = "approval"
        if selected_category not in {"chat", "task", "approval", "system"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported notification category '{selected_category}'.",
            )
    return only_unread, selected_category


@router.get("/notifications", response_model=NotificationListResponse)
async def list_notifications(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    filter: str | None = Query(default=None, max_length=32),
    category: str | None = Query(default=None, max_length=32),
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> NotificationListResponse:
    """List caller-owned notification history with All/Unread/Chat/Approvals filters."""
    only_unread, selected_category = _normalize_filter(filter, category, unread_only)
    db = request.app.state.db
    rows = await db.list_notifications(
        principal.user_id,
        limit=limit,
        offset=offset,
        unread_only=only_unread,
        category=selected_category,
    )
    unread_count = await db.count_unread_notifications(principal.user_id)
    return NotificationListResponse(
        items=[NotificationResponse(**notification_to_public(row)) for row in rows],
        unread_count=unread_count,
        limit=limit,
        offset=offset,
    )


@router.get("/notifications/unread-count", response_model=UnreadCountResponse)
async def get_unread_count(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> UnreadCountResponse:
    """Return the authoritative unread count for the authenticated user."""
    count = await request.app.state.db.count_unread_notifications(principal.user_id)
    return UnreadCountResponse(unread_count=count)


@router.get("/notifications/events", response_class=EventSourceResponse)
async def notification_events(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> AsyncIterable[ServerSentEvent]:
    """Per-user live SSE stream for in-app notifications & cross-device state sync."""
    db = request.app.state.db
    svc = _svc(request)
    if svc is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Notification service is unavailable.",
        )
    user_id = principal.user_id
    unread = await db.count_unread_notifications(user_id)
    yield ServerSentEvent(
        event="connected",
        data={"user_id": user_id, "unread_count": unread},
    )
    async for ev in svc.subscribe_user(user_id):
        if await request.is_disconnected():
            break
        yield ev


@router.get("/notifications/preferences", response_model=NotificationPreferencesResponse)
async def get_notification_preferences(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> NotificationPreferencesResponse:
    """Return per-user notification toggles (synced across all devices)."""
    prefs = await request.app.state.db.get_notification_preferences(principal.user_id)
    return NotificationPreferencesResponse(**prefs)


@router.patch("/notifications/preferences", response_model=NotificationPreferencesResponse)
async def update_notification_preferences(
    request: Request,
    body: NotificationPreferencesUpdate,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> NotificationPreferencesResponse:
    """Persist partial notification toggles and broadcast them to the user's devices."""
    updates = body.model_dump(exclude_unset=True)
    prefs = await request.app.state.db.update_notification_preferences(
        principal.user_id, updates
    )
    public = NotificationPreferencesResponse(**prefs).model_dump()
    _publish(request, principal.user_id, "notification_preferences", public)
    return NotificationPreferencesResponse(**prefs)


@router.post("/notifications/read-all")
async def mark_all_read(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Mark every unread notification for the caller as read."""
    updated = await request.app.state.db.mark_all_notifications_read(principal.user_id)
    _publish(
        request,
        principal.user_id,
        "notifications_read_all",
        {"unread_count": 0, "updated": updated},
    )
    return {"updated": updated, "unread_count": 0}


@router.post("/notifications/deliveries/retry", response_model=DeliveryRetryResponse)
async def retry_failed_notification_deliveries(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> DeliveryRetryResponse:
    """Retry the caller's failed external-channel deliveries (never other users')."""
    svc = _svc(request)
    if svc is None:
        return DeliveryRetryResponse()
    try:
        result = await svc.retry_failed_deliveries(user_id=principal.user_id)
    except Exception:
        logger.exception("Manual notification retry failed (isolated)")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Notification delivery retry failed.",
        ) from None
    return DeliveryRetryResponse(**result)


@router.post("/notifications/devices", response_model=NotificationDeviceResponse)
async def register_notification_device(
    request: Request,
    body: NotificationDeviceRegisterRequest,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> NotificationDeviceResponse:
    """Bind/refresh a push-capable device strictly to the authenticated user."""
    try:
        row = await request.app.state.db.upsert_notification_device(
            user_id=principal.user_id,
            device_key=body.device_key,
            device_name=body.device_name,
            platform=body.platform,
            push_provider=body.push_provider,
            push_token=body.push_token,
            push_endpoint=body.push_endpoint,
            push_auth=body.push_auth,
            push_p256dh=body.push_p256dh,
            enabled=body.enabled,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return _device_public(row)


@router.get("/notifications/devices", response_model=NotificationDevicesResponse)
async def list_notification_devices(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> NotificationDevicesResponse:
    """List notification devices bound to the authenticated user only."""
    rows = await request.app.state.db.list_notification_devices(principal.user_id)
    return NotificationDevicesResponse(devices=[_device_public(r) for r in rows])


@router.delete("/notifications/devices/{device_id}")
async def delete_notification_device(
    device_id: str,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Unbind a push device owned by the caller (others appear missing)."""
    deleted = await request.app.state.db.delete_notification_device(
        device_id, principal.user_id
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Notification device '{device_id}' not found.",
        )
    return {"device_id": device_id, "deleted": True}


@router.delete("/notifications")
async def clear_notifications(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    only_read: bool = Query(default=False),
) -> dict[str, Any]:
    """Clear the caller's notification history (all or already-read only)."""
    deleted = await request.app.state.db.clear_notifications(
        principal.user_id, only_read=only_read
    )
    unread = await request.app.state.db.count_unread_notifications(principal.user_id)
    _publish(
        request,
        principal.user_id,
        "notifications_cleared",
        {"deleted": deleted, "unread_count": unread},
    )
    return {"deleted": deleted, "unread_count": unread}


@router.post("/notifications/{notification_id}/read", response_model=NotificationResponse)
async def mark_notification_read(
    notification_id: str,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    body: NotificationReadRequest | None = None,
) -> NotificationResponse:
    """Mark one caller-owned notification read/unread and sync other devices."""
    is_read = body.is_read if body is not None else True
    row = await request.app.state.db.mark_notification_read(
        notification_id, principal.user_id, is_read=is_read
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Notification '{notification_id}' not found.",
        )
    public = notification_to_public(row)
    unread = await request.app.state.db.count_unread_notifications(principal.user_id)
    _publish(
        request,
        principal.user_id,
        "notification_updated",
        {**public, "unread_count": unread},
    )
    return NotificationResponse(**public)


@router.delete("/notifications/{notification_id}")
async def delete_one_notification(
    notification_id: str,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Delete one notification only when owned by the authenticated caller."""
    deleted = await request.app.state.db.delete_notification(
        notification_id, principal.user_id
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Notification '{notification_id}' not found.",
        )
    unread = await request.app.state.db.count_unread_notifications(principal.user_id)
    _publish(
        request,
        principal.user_id,
        "notification_deleted",
        {
            "notification_id": notification_id,
            "deleted": True,
            "unread_count": unread,
        },
    )
    return {"notification_id": notification_id, "deleted": True, "unread_count": unread}

"""Protected /api/v1/sync/* incremental cross-device sync endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from liteagent.config import Settings, get_settings
from liteagent.security import AuthPrincipal, get_current_principal
from liteagent.sync.service import SYNC_ENTITY_TYPES, SyncService

router = APIRouter(
    prefix="/api/v1",
    tags=["sync"],
)


class SyncChange(BaseModel):
    """One offline-originated entity mutation."""

    entity_type: str = Field(min_length=1, max_length=40)
    data: dict[str, Any]
    deleted: bool = False


class SyncPushRequest(BaseModel):
    """Batch push from a device with stable device id and optional idempotency key."""

    device_id: str = Field(min_length=1, max_length=120)
    idempotency_key: str | None = Field(default=None, max_length=128)
    changes: list[SyncChange] = Field(default_factory=list, max_length=1000)


def _service(request: Request, settings: Settings) -> SyncService:
    svc = getattr(request.app.state, "sync_service", None)
    if isinstance(svc, SyncService):
        return svc
    svc = SyncService(request.app.state.db, settings)
    request.app.state.sync_service = svc
    return svc


@router.get("/sync/pull")
async def sync_pull(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    settings: Annotated[Settings, Depends(get_settings)],
    since: Annotated[str | None, Query(max_length=64)] = None,
    device_id: Annotated[str, Query(max_length=120)] = "",
    entity_types: Annotated[str | None, Query(max_length=500)] = None,
    include_chunks: Annotated[bool, Query()] = True,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> dict[str, Any]:
    """Incrementally pull canonical entities changed since the last cursor."""
    requested: list[str] | None = None
    if entity_types:
        requested = [t.strip() for t in entity_types.split(",") if t.strip()]
        if any(t not in SYNC_ENTITY_TYPES for t in requested):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown entity type in '{entity_types}'.",
            )
    try:
        return await _service(request, settings).pull(
            owner_id=principal.user_id,
            since=since,
            device_id=device_id,
            entity_types=requested,
            include_chunks=include_chunks,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/sync/push")
async def sync_push(
    body: SyncPushRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """Apply a batch of offline changes idempotently and report conflicts."""
    try:
        return await _service(request, settings).push(
            owner_id=principal.user_id,
            device_id=body.device_id,
            changes=[c.model_dump() for c in body.changes],
            idempotency_key=body.idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/sync/info")
async def sync_info(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Advertise supported sync entities and the shared embedding contract."""
    contract = await request.app.state.db.get_embedding_contract()
    if contract is None:
        contract = {
            "model": settings.embedding_model,
            "dim": settings.embedding_dim,
            "version": settings.embedding_version,
        }
    return {
        "entity_types": list(SYNC_ENTITY_TYPES),
        "embedding_contract": contract,
        "owner_id": principal.user_id,
    }

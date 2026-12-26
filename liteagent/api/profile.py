"""Public & Admin REST/SSE API for the Global Developer Profile / My Identity."""

from __future__ import annotations

from collections.abc import AsyncIterable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field

from liteagent.admin_events import publish_admin_event
from liteagent.profile import (
    AVATAR_FILENAME_RE,
    MAX_AVATAR_BYTES,
    avatars_dir_for_db,
    delete_avatar_file,
    get_profile_hub,
    save_avatar_bytes,
    validate_and_normalize_profile_input,
)
from liteagent.security import require_admin

public_router = APIRouter(tags=["profile"])
admin_router = APIRouter(tags=["admin-profile"], dependencies=[Depends(require_admin)])

_MEDIA_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "webp": "image/webp",
}


class SocialLinkInput(BaseModel):
    """Flexible custom social link payload."""

    platform: str = Field(default="other", max_length=32)
    label: str = Field(default="", max_length=40)
    url: str = Field(default="", max_length=500)


class DeveloperProfileUpdateRequest(BaseModel):
    """Admin payload to update the global developer profile."""

    display_name: str = Field(default="", max_length=80)
    professional_title: str = Field(default="", max_length=100)
    bio: str = Field(default="", max_length=600)
    email: str = Field(default="", max_length=160)
    phone: str = Field(default="", max_length=32)
    location: str = Field(default="", max_length=100)
    portfolio_url: str = Field(default="", max_length=500)
    website_url: str = Field(default="", max_length=500)
    linkedin_url: str = Field(default="", max_length=500)
    github_url: str = Field(default="", max_length=500)
    instagram: str = Field(default="", max_length=200)
    social_links: list[SocialLinkInput] = Field(default_factory=list, max_length=12)
    is_visible: bool = True


async def _load_cached_pair(request: Request) -> tuple[dict[str, Any], dict[str, Any]]:
    hub = get_profile_hub()
    pub = hub.get_public()
    adm = hub.get_admin()
    if pub is not None and adm is not None:
        return pub, adm
    row = await request.app.state.db.get_developer_profile_row()
    return hub.set_from_row(row)


def _broadcast_profile(pub: dict[str, Any]) -> None:
    get_profile_hub().publish_update(pub)
    publish_admin_event(
        "profile_changed",
        {"etag": pub.get("etag", ""), "is_visible": bool(pub.get("is_visible"))},
    )


@public_router.get("/api/v1/profile")
@public_router.get("/api/profile")
async def get_public_profile(request: Request) -> Response:
    """Return ONLY configured public profile fields (empty shell when hidden)."""
    pub, _ = await _load_cached_pair(request)
    etag = f'"{pub.get("etag", "")}"'
    if_none = request.headers.get("If-None-Match", "")
    if if_none and if_none == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag})
    return JSONResponse(
        content=pub,
        headers={
            "ETag": etag,
            "Cache-Control": "public, max-age=30, must-revalidate",
        },
    )


@public_router.get("/api/v1/profile/events", response_class=EventSourceResponse)
async def stream_profile_events(request: Request) -> AsyncIterable[ServerSentEvent]:
    """Lightweight public SSE stream pushing profile_changed updates to all clients."""
    hub = get_profile_hub()
    async for event in hub.subscribe():
        if await request.is_disconnected():
            break
        yield event


@public_router.get("/api/v1/profile/avatar/{filename}")
async def get_profile_avatar(filename: str, request: Request) -> Response:
    """Safely serve the uploaded developer profile avatar image."""
    if not AVATAR_FILENAME_RE.match(filename):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Avatar not found.")
    folder = avatars_dir_for_db(request.app.state.settings.db_path)
    target = (folder / filename).resolve()
    if target.parent != folder.resolve() or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Avatar not found.")
    ext = target.suffix.lstrip(".").lower()
    return FileResponse(
        target,
        media_type=_MEDIA_TYPES.get(ext, "application/octet-stream"),
        headers={
            "Cache-Control": "public, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )


@admin_router.get("/api/v1/admin/profile")
@admin_router.get("/api/admin/profile")
async def get_admin_profile(request: Request) -> dict[str, Any]:
    """Return full editable developer profile settings for authorized admins."""
    _, adm = await _load_cached_pair(request)
    return adm


@admin_router.put("/api/v1/admin/profile")
@admin_router.put("/api/admin/profile")
async def update_admin_profile(
    body: DeveloperProfileUpdateRequest,
    request: Request,
) -> dict[str, Any]:
    """Validate, persist, invalidate cache, audit, and broadcast developer profile updates."""
    db = request.app.state.db
    existing = await db.get_developer_profile_row()
    try:
        normalized = validate_and_normalize_profile_input(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    normalized["avatar_filename"] = str((existing or {}).get("avatar_filename", "") or "")
    saved_row = await db.upsert_developer_profile(normalized)
    pub, adm = get_profile_hub().set_from_row(saved_row)
    _broadcast_profile(pub)

    admin_id = str(getattr(request.state, "admin_username", "admin") or "admin")
    await db.log_admin_audit(
        admin_id=admin_id,
        action="admin.profile.update",
        resource_type="developer_profile",
        resource_id="default",
        result="ok",
        request_id=request.headers.get("X-Request-ID", ""),
    )
    return adm


@admin_router.post("/api/v1/admin/profile/avatar")
@admin_router.post("/api/admin/profile/avatar")
async def upload_profile_avatar(
    request: Request,
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    """Upload PNG/JPEG/WebP avatar (<=2 MB, verified by magic bytes)."""
    db = request.app.state.db
    raw = await file.read(MAX_AVATAR_BYTES + 1)
    if len(raw) > MAX_AVATAR_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Avatar image must be 2 MB or smaller.",
        )

    existing = await db.get_developer_profile_row()
    old_fn = str((existing or {}).get("avatar_filename", "") or "")
    try:
        new_fn = save_avatar_bytes(request.app.state.settings.db_path, raw, old_filename=old_fn)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    merged = dict(existing or {})
    merged["avatar_filename"] = new_fn
    merged["social_links"] = (
        merged.get("social_links")
        if isinstance(merged.get("social_links"), list)
        else []
    )
    if "social_links_json" in merged and not merged["social_links"]:
        import json

        try:
            parsed = json.loads(str(merged["social_links_json"] or "[]"))
            merged["social_links"] = parsed if isinstance(parsed, list) else []
        except Exception:
            merged["social_links"] = []

    saved_row = await db.upsert_developer_profile(merged)
    pub, adm = get_profile_hub().set_from_row(saved_row)
    _broadcast_profile(pub)

    admin_id = str(getattr(request.state, "admin_username", "admin") or "admin")
    await db.log_admin_audit(
        admin_id=admin_id,
        action="admin.profile.avatar_upload",
        resource_type="developer_profile",
        resource_id="default",
        result="ok",
        request_id=request.headers.get("X-Request-ID", ""),
    )
    return adm


@admin_router.delete("/api/v1/admin/profile/avatar")
@admin_router.delete("/api/admin/profile/avatar")
async def remove_profile_avatar(request: Request) -> dict[str, Any]:
    """Delete the current developer profile avatar image."""
    db = request.app.state.db
    existing = await db.get_developer_profile_row()
    if existing:
        old_fn = str(existing.get("avatar_filename", "") or "")
        delete_avatar_file(request.app.state.settings.db_path, old_fn)
        import json

        merged = dict(existing)
        merged["avatar_filename"] = ""
        try:
            parsed = json.loads(str(existing.get("social_links_json") or "[]"))
            merged["social_links"] = parsed if isinstance(parsed, list) else []
        except Exception:
            merged["social_links"] = []
        saved_row = await db.upsert_developer_profile(merged)
        pub, adm = get_profile_hub().set_from_row(saved_row)
    else:
        pub, adm = get_profile_hub().set_from_row(None)
    _broadcast_profile(pub)

    admin_id = str(getattr(request.state, "admin_username", "admin") or "admin")
    await db.log_admin_audit(
        admin_id=admin_id,
        action="admin.profile.avatar_delete",
        resource_type="developer_profile",
        resource_id="default",
        result="ok",
        request_id=request.headers.get("X-Request-ID", ""),
    )
    return adm

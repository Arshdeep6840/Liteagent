"""Self-service personal Bearer token endpoints for multi-user session isolation."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from liteagent.security import AuthPrincipal, get_current_principal

router = APIRouter(prefix="/api/v1/tokens", tags=["tokens"])


class GenerateTokenRequest(BaseModel):
    """Optional friendly label for a new personal token."""

    label: str = Field(default="", max_length=80)


@router.post("/generate", status_code=status.HTTP_201_CREATED)
async def generate_personal_token(
    body: GenerateTokenRequest,
    request: Request,
) -> dict[str, object]:
    """Generate a unique high-entropy personal token and return it ONCE.

    Only the SHA-256 hash is persisted in SQLite. Users must save this token
    securely and paste the same token into mobile, desktop, and web clients
    to sync their private chats across devices.
    """
    db = request.app.state.db
    created = await db.create_user_token(label=body.label)
    return {
        **created,
        "warning": (
            "Keep this token secure! Only a one-way hash is stored, so it cannot "
            "be recovered if lost. Paste it into your mobile and desktop apps to "
            "access your private chats across devices."
        ),
    }


@router.get("/me")
async def get_token_identity(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, object]:
    """Return the caller's isolated user identity and session count."""
    count = await request.app.state.db.count_sessions_for_owner(principal.user_id)
    return {
        "user_id": principal.user_id,
        "role": principal.role,
        "is_admin": principal.is_admin,
        "auth_kind": principal.auth_kind,
        "token_prefix": principal.token_prefix,
        "session_count": count,
    }


@router.post("/revoke")
async def revoke_my_token(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, object]:
    """Revoke the caller's personal token (cannot revoke the master .env token)."""
    if principal.auth_kind != "user_token" or not principal.token_hash:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot revoke the master .env token via API.",
        )
    revoked = await request.app.state.db.revoke_user_token(principal.token_hash)
    return {"revoked": revoked, "user_id": principal.user_id}

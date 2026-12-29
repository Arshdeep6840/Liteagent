"""Protected /api/v1/sessions endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from liteagent.config import Settings, get_settings
from liteagent.schemas import (
    MessageResponse,
    SessionCreate,
    SessionMessagesResponse,
    SessionResponse,
    SessionUpdate,
    ToolTraceResponse,
)
from liteagent.security import AuthPrincipal, get_current_principal

router = APIRouter(
    prefix="/api/v1",
    tags=["sessions"],
)


@router.get("/sessions", response_model=list[SessionResponse])
async def list_sessions(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[SessionResponse]:
    """List conversation sessions owned by the caller's token."""
    rows = await request.app.state.db.list_sessions(
        limit=limit,
        offset=offset,
        owner_id=principal.user_id,
    )
    return [SessionResponse(**r) for r in rows]


@router.post("/sessions", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
async def create_session(
    body: SessionCreate,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> SessionResponse:
    """Create a new conversation session owned by the caller's token."""
    model = body.active_model or settings.model
    row = await request.app.state.db.create_session(
        title=body.title,
        active_model=model,
        owner_id=principal.user_id,
    )
    return SessionResponse(**row)


@router.get("/sessions/{session_id}/messages", response_model=SessionMessagesResponse)
async def list_session_messages(
    session_id: str,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SessionMessagesResponse:
    """Retrieve paginated message history and tool traces for a caller-owned session."""
    db = request.app.state.db
    if await db.get_session(session_id, owner_id=principal.user_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    rows = await db.get_messages(session_id, limit=limit, offset=offset)
    traces = await db.get_session_tool_traces(session_id)
    messages = [
        MessageResponse(
            **{
                **r,
                "conversation_id": str(r["session_id"]),
                "client_id": r.get("client_id"),
                "device_id": r.get("device_id") or "server",
                "version": int(r.get("version") or 1),
                "updated_at": r.get("updated_at") or r.get("created_at"),
            }
        )
        for r in rows
    ]
    return SessionMessagesResponse(
        session_id=session_id,
        messages=messages,
        tool_traces=[ToolTraceResponse(**t) for t in traces],
        limit=limit,
        offset=offset,
    )


@router.patch("/sessions/{session_id}", response_model=SessionResponse)
async def update_session(
    session_id: str,
    body: SessionUpdate,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> SessionResponse:
    """Rename a caller-owned session or update its active model."""
    title = body.title.strip() if body.title is not None else None
    if body.title is not None and not title:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Session title cannot be empty.",
        )
    row = await request.app.state.db.update_session(
        session_id,
        title=title,
        active_model=body.active_model,
        owner_id=principal.user_id,
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    return SessionResponse(**row)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: str,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> Response:
    """Delete a caller-owned session and cascade to messages, task_runs, and tool_audit_log."""
    deleted = await request.app.state.db.delete_session(
        session_id,
        owner_id=principal.user_id,
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)

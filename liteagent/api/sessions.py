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
    ToolTraceResponse,
)
from liteagent.security import verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["sessions"],
    dependencies=[Depends(verify_bearer_token)],
)


@router.get("/sessions", response_model=list[SessionResponse])
async def list_sessions(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[SessionResponse]:
    """List conversation sessions ordered by most recent update."""
    rows = await request.app.state.db.list_sessions(limit=limit, offset=offset)
    return [SessionResponse(**r) for r in rows]


@router.post("/sessions", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
async def create_session(
    body: SessionCreate,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> SessionResponse:
    """Create a new conversation session."""
    model = body.active_model or settings.model
    row = await request.app.state.db.create_session(title=body.title, active_model=model)
    return SessionResponse(**row)


@router.get("/sessions/{session_id}/messages", response_model=SessionMessagesResponse)
async def list_session_messages(
    session_id: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SessionMessagesResponse:
    """Retrieve paginated message history and tool traces for a session."""
    db = request.app.state.db
    if await db.get_session(session_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    rows = await db.get_messages(session_id, limit=limit, offset=offset)
    traces = await db.get_session_tool_traces(session_id)
    return SessionMessagesResponse(
        session_id=session_id,
        messages=[MessageResponse(**r) for r in rows],
        tool_traces=[ToolTraceResponse(**t) for t in traces],
        limit=limit,
        offset=offset,
    )


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(session_id: str, request: Request) -> Response:
    """Delete a session and cascade to messages, task_runs, and tool_audit_log."""
    deleted = await request.app.state.db.delete_session(session_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)

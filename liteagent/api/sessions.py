"""Protected /api/v1/sessions endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from liteagent.config import Settings, get_settings
from liteagent.schemas import MessageResponse, SessionCreate, SessionResponse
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


@router.get("/sessions/{session_id}/messages", response_model=list[MessageResponse])
async def list_session_messages(session_id: str, request: Request) -> list[MessageResponse]:
    """Retrieve message history for a session."""
    db = request.app.state.db
    if await db.get_session(session_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    rows = await db.list_messages(session_id)
    return [MessageResponse(**r) for r in rows]

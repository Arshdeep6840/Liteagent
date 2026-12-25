"""Protected /api/v1/sessions/{id}/events SSE endpoint for cross-device live sync."""

from __future__ import annotations

import json
from collections.abc import AsyncIterable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.sse import EventSourceResponse, ServerSentEvent

from liteagent.schemas import SSEApprovalRequiredEvent
from liteagent.security import verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["events"],
    dependencies=[Depends(verify_bearer_token)],
)


async def _ensure_session(session_id: str, request: Request) -> str:
    if await request.app.state.db.get_session(session_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    return session_id


@router.get("/sessions/{session_id}/events", response_class=EventSourceResponse)
async def session_events(
    session_id: Annotated[str, Depends(_ensure_session)],
    request: Request,
) -> AsyncIterable[ServerSentEvent]:
    """Read-only SSE subscription replaying pending approvals and streaming live events."""
    db = request.app.state.db
    event_bus = request.app.state.event_bus

    for item in await db.list_pending_approvals(session_id):
        yield ServerSentEvent(
            event="approval_required",
            data=SSEApprovalRequiredEvent(
                approval_id=str(item["id"]),
                tool_name=str(item["tool_name"]),
                risk_tier=int(item["risk_tier"]),
                args=json.loads(item["args_json"] or "{}"),
                expires_at=str(item["expires_at"]),
            ).model_dump(),
        )

    async for ev in event_bus.subscribe(session_id):
        if await request.is_disconnected():
            break
        yield ev

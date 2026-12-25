"""Protected /api/v1/chat/stream SSE and /api/v1/tasks/{id}/cancel endpoints."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.sse import EventSourceResponse, ServerSentEvent

from liteagent.agent.runtime import estimate_tokens
from liteagent.config import Settings, get_settings
from liteagent.schemas import ChatStreamRequest, TaskRunResponse
from liteagent.security import verify_bearer_token
from liteagent.vision import preprocess_base64_image

router = APIRouter(
    prefix="/api/v1",
    tags=["chat"],
    dependencies=[Depends(verify_bearer_token)],
)


async def _resolve_session(
    body: ChatStreamRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, object]:
    db = request.app.state.db
    if body.session_id:
        existing = await db.get_session(body.session_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session '{body.session_id}' not found.",
            )
        return existing

    title = body.prompt.strip().splitlines()[0][:80] or "New Session"
    return await db.create_session(
        title=title,
        active_model=body.model_override or settings.model,
    )


@router.post("/chat/stream", response_class=EventSourceResponse)
async def chat_stream(
    body: ChatStreamRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    session: Annotated[dict[str, object], Depends(_resolve_session)],
) -> AsyncIterable[ServerSentEvent]:
    """Stream Pydantic AI execution (with optional vision & memory) over SSE."""
    db = request.app.state.db
    runtime = request.app.state.runtime
    session_id = str(session["id"])

    image_attachments: list[tuple[bytes, str]] = []
    for raw_b64 in body.images:
        try:
            processed = await asyncio.to_thread(preprocess_base64_image, raw_b64)
            image_attachments.append(processed)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if image_attachments and not body.model_override:
        model_name = settings.vision_model
        route_stage = "vision"
    else:
        router_svc = getattr(request.app.state, "model_router", None)
        if router_svc is not None:
            decision = await router_svc.route(body.prompt, model_override=body.model_override)
            model_name = decision.model
            route_stage = decision.stage
        else:
            model_name = body.model_override or settings.model
            route_stage = "default"

    memory_context: list[str] = []
    memory_store = getattr(request.app.state, "memory_store", None)
    if memory_store is not None:
        mems = await memory_store.retrieve_for_turn(body.prompt)
        memory_context = [f"[{m['category']}] {m['content']}" for m in mems]

    max_steps = min(body.max_steps, settings.max_steps)

    await db.add_message(
        session_id=session_id,
        role="user",
        content=body.prompt,
        token_count=estimate_tokens(body.prompt),
    )
    history = await db.list_messages(session_id)

    async for ev in runtime.stream_chat(
        session_id=session_id,
        prompt=body.prompt,
        history_rows=history,
        model_name=model_name,
        system_prompt=body.system_prompt,
        max_steps=max_steps,
        temperature=body.temperature,
        is_disconnected=request.is_disconnected,
        image_attachments=image_attachments,
        route_stage=route_stage,
        memory_context=memory_context,
    ):
        yield ev


@router.get("/tasks/{task_run_id}", response_model=TaskRunResponse)
async def get_task_run(task_run_id: str, request: Request) -> TaskRunResponse:
    """Inspect a task run's status, step_count, and intermediate checkpoint state."""
    row = await request.app.state.db.get_task_run(task_run_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Task run '{task_run_id}' not found.",
        )
    return TaskRunResponse(**row)


@router.post("/tasks/{task_run_id}/cancel")
async def cancel_task(task_run_id: str, request: Request) -> dict[str, object]:
    """Cancel an active task run immediately."""
    cancelled = request.app.state.runtime.cancel_task(task_run_id)
    return {"task_run_id": task_run_id, "cancelled": cancelled}

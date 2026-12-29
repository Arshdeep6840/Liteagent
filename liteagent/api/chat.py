"""Protected /api/v1/chat/stream SSE and /api/v1/tasks/{id}/cancel endpoints."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.sse import EventSourceResponse, ServerSentEvent

from liteagent.agent.runtime import estimate_tokens
from liteagent.config import Settings, get_settings
from liteagent.control.fast_actions import detect_fast_action_tool, try_fast_action
from liteagent.schemas import (
    ChatStreamRequest,
    SSEDoneEvent,
    SSEStatusEvent,
    SSETokenEvent,
    SSEToolResultEvent,
    SSEToolStartEvent,
    TaskRunResponse,
)
from liteagent.security import AuthPrincipal, get_current_principal
from liteagent.vision import preprocess_base64_image

router = APIRouter(
    prefix="/api/v1",
    tags=["chat"],
)


async def _notify_chat_completed(
    request: Request,
    *,
    owner_id: str,
    session_id: str,
    task_run_id: str,
    preview: str,
    route: str,
) -> None:
    """Best-effort chat completion notification; never blocks or breaks SSE."""
    svc = getattr(request.app.state, "notifications", None)
    if svc is None:
        runtime = getattr(request.app.state, "runtime", None)
        svc = getattr(runtime, "notifications", None)
    if svc is None:
        return
    try:
        await svc.notify_chat_completed(
            owner_id=owner_id,
            session_id=session_id,
            task_run_id=task_run_id,
            preview=preview,
            route=route,
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        pass


async def _resolve_session(
    body: ChatStreamRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, object]:
    db = request.app.state.db
    if body.session_id:
        existing = await db.get_session(body.session_id, owner_id=principal.user_id)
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
        owner_id=principal.user_id,
    )


@router.post("/chat/stream", response_class=EventSourceResponse)
async def chat_stream(
    body: ChatStreamRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    session: Annotated[dict[str, object], Depends(_resolve_session)],
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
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

    from liteagent.perf import is_trivial_greeting

    # Fast-path deterministic actions (e.g. "open youtube", "pc status", "157 * 284") in <20ms
    # AFTER checking PermissionManager & Emergency Stop (never bypass backend gates!).
    if not image_attachments and settings.host_control_enabled:
        t0 = time.perf_counter()
        cand = detect_fast_action_tool(body.prompt)
        allow_fast = True
        if cand is not None and cand[0] != "calculator":
            perm_mgr = getattr(request.app.state, "permission_manager", None)
            if perm_mgr is not None:
                decision = await perm_mgr.evaluate(
                    owner_id=principal.user_id,
                    tool_name=cand[0],
                    server_name=cand[1],
                    risk_tier=cand[2],
                    args={},
                )
                if decision.action == "reject":
                    model_name = body.model_override or settings.model
                    blocked_msg = (
                        f"Permission denied: `{cand[0]}` was **not** executed. "
                        f"{decision.reason}"
                    )
                    await db.add_message(
                        session_id=session_id,
                        role="user",
                        content=body.prompt,
                        token_count=estimate_tokens(body.prompt),
                    )
                    task_run_id = await db.create_task_run(
                        session_id=session_id,
                        status="running",
                        state_json=json.dumps(
                            {"route": "fast_action_blocked", "tool": cand[0]}
                        ),
                    )
                    await db.update_task_run(
                        task_run_id,
                        status="completed",
                        step_count=0,
                        state_json=json.dumps(
                            {"route": "fast_action_blocked", "tool": cand[0]}
                        ),
                        completed=True,
                    )
                    await db.add_message(
                        session_id=session_id,
                        role="assistant",
                        content=blocked_msg,
                        token_count=estimate_tokens(blocked_msg),
                    )
                    await _notify_chat_completed(
                        request,
                        owner_id=principal.user_id,
                        session_id=session_id,
                        task_run_id=task_run_id,
                        preview=blocked_msg,
                        route="permission_blocked",
                    )
                    yield ServerSentEvent(
                        event="status",
                        data=SSEStatusEvent(
                            task_run_id=task_run_id,
                            session_id=session_id,
                            stage="planning",
                            step=0,
                            model=model_name,
                            route="permission_blocked",
                        ).model_dump(),
                    )
                    yield ServerSentEvent(
                        event="token",
                        data=SSETokenEvent(delta=blocked_msg).model_dump(),
                    )
                    yield ServerSentEvent(
                        event="done",
                        data=SSEDoneEvent(
                            task_run_id=task_run_id,
                            session_id=session_id,
                            total_steps=0,
                            status="completed",
                        ).model_dump(),
                    )
                    return
                if decision.action == "ask":
                    allow_fast = False

        fast = await asyncio.to_thread(try_fast_action, body.prompt) if allow_fast else None
        if fast is not None:
            model_name = body.model_override or settings.model
            await db.add_message(
                session_id=session_id,
                role="user",
                content=body.prompt,
                token_count=estimate_tokens(body.prompt),
            )
            duration_ms = int((time.perf_counter() - t0) * 1000)
            state_payload = json.dumps({"route": "fast_action", "tool": fast.tool_name})
            task_run_id = await db.create_task_run(
                session_id=session_id,
                status="running",
                state_json=state_payload,
            )
            await db.update_task_run(
                task_run_id,
                status="completed",
                step_count=1,
                state_json=state_payload,
                completed=True,
            )
            await db.log_tool_audit(
                task_run_id=task_run_id,
                tool_name=fast.tool_name,
                risk_tier=fast.risk_tier,
                args_json=json.dumps(fast.args, ensure_ascii=False),
                approval_status="auto",
                output_preview=fast.output_preview,
                duration_ms=duration_ms,
            )
            await db.add_message(
                session_id=session_id,
                role="assistant",
                content=fast.reply,
                token_count=estimate_tokens(fast.reply),
            )
            await db.record_run_metric(
                task_run_id=task_run_id,
                model=model_name,
                route_stage="fast_action",
                ttft_ms=float(duration_ms),
                total_ms=float(duration_ms),
                step_count=1,
                first_attempt_valid=True,
            )
            await _notify_chat_completed(
                request,
                owner_id=principal.user_id,
                session_id=session_id,
                task_run_id=task_run_id,
                preview=fast.reply,
                route="fast_action",
            )
            from liteagent.telemetry import RequestTrace, get_telemetry_store, infer_provider

            f_trace = RequestTrace(
                model=model_name,
                provider=infer_provider(settings.llm_base_url),
                exec_mode="fast_action",
                intent=fast.tool_name,
                tool_ms=float(duration_ms),
                ttft_ms=float(duration_ms),
                output_tokens=estimate_tokens(fast.reply),
                llm_calls=0,
                tool_timings=[
                    {"tool_name": fast.tool_name, "duration_ms": duration_ms, "ok": True}
                ],
            )
            get_telemetry_store().record(f_trace.finalize(t_start=t0, status="ok"))
            yield ServerSentEvent(
                event="status",
                data=SSEStatusEvent(
                    task_run_id=task_run_id,
                    session_id=session_id,
                    stage="calling_tool",
                    step=1,
                    model=model_name,
                    route="fast_action",
                ).model_dump(),
            )
            yield ServerSentEvent(
                event="tool_start",
                data=SSEToolStartEvent(
                    tool_name=fast.tool_name,
                    risk_tier=fast.risk_tier,
                    args=fast.args,
                ).model_dump(),
            )
            yield ServerSentEvent(
                event="tool_result",
                data=SSEToolResultEvent(
                    tool_name=fast.tool_name,
                    ok=True,
                    output_preview=fast.output_preview[:300],
                    duration_ms=duration_ms,
                ).model_dump(),
            )
            yield ServerSentEvent(
                event="token",
                data=SSETokenEvent(delta=fast.reply).model_dump(),
            )
            yield ServerSentEvent(
                event="done",
                data=SSEDoneEvent(
                    task_run_id=task_run_id,
                    session_id=session_id,
                    total_steps=1,
                    status="completed",
                ).model_dump(),
            )
            return

    # Run model routing, memory retrieval (skipped for trivial greetings), and user save
    # concurrently so independent I/O never adds serial latency.
    router_svc = getattr(request.app.state, "model_router", None)
    memory_store = getattr(request.app.state, "memory_store", None)
    skip_memory = not image_attachments and is_trivial_greeting(body.prompt)

    async def _resolve_model() -> tuple[str, str]:
        if image_attachments and not body.model_override:
            return settings.vision_model, "vision"
        if router_svc is not None:
            decision = await router_svc.route(body.prompt, model_override=body.model_override)
            return decision.model, decision.stage
        return body.model_override or settings.model, "default"

    async def _fetch_mem() -> list[str]:
        if memory_store is None or skip_memory:
            return []
        mems = await memory_store.retrieve_for_turn(body.prompt)
        return [f"[{m['category']}] {m['content']}" for m in mems]

    (model_name, route_stage), memory_context, _ = await asyncio.gather(
        _resolve_model(),
        _fetch_mem(),
        db.add_message(
            session_id=session_id,
            role="user",
            content=body.prompt,
            token_count=estimate_tokens(body.prompt),
        ),
    )

    max_steps = min(body.max_steps, settings.max_steps)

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
        owner_id=str(session.get("owner_id") or "local-owner"),
    ):
        yield ev


@router.get("/tasks/{task_run_id}", response_model=TaskRunResponse)
async def get_task_run(
    task_run_id: str,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> TaskRunResponse:
    """Inspect a task run's status, step_count, and intermediate checkpoint state."""
    row = await request.app.state.db.get_task_run_for_owner(
        task_run_id, principal.user_id
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Task run '{task_run_id}' not found.",
        )
    return TaskRunResponse(**row)


@router.post("/tasks/{task_run_id}/cancel")
async def cancel_task(
    task_run_id: str,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, object]:
    """Cancel a caller-owned active task run immediately."""
    row = await request.app.state.db.get_task_run_for_owner(
        task_run_id, principal.user_id
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Task run '{task_run_id}' not found.",
        )
    cancelled = request.app.state.runtime.cancel_task(task_run_id)
    if not cancelled and row.get("status") in {"running", "waiting_approval"}:
        cancelled = await request.app.state.db.cancel_task_run_for_owner(
            task_run_id, principal.user_id
        )
    return {"task_run_id": task_run_id, "cancelled": cancelled}

"""Pydantic AI agent runtime with step limits, 180s timeout, and 80% context pruning."""

from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from fastapi.sse import ServerSentEvent
from pydantic import BaseModel
from pydantic_ai import (
    Agent,
    BinaryContent,
    CancellationToken,
    ModelRetry,
    RunContext,
    UsageLimitExceeded,
)
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    UserPromptPart,
)
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets.abstract import AbstractToolset, ToolsetTool
from pydantic_ai.usage import UsageLimits

from liteagent.agent.event_bus import SessionEventBus
from liteagent.agent.mcp_client import MCPClientManager
from liteagent.config import Settings
from liteagent.control.planner import AUTONOMOUS_SYSTEM_INSTRUCTIONS
from liteagent.db import Database
from liteagent.perf import is_trivial_greeting
from liteagent.schemas import SSEDoneEvent, SSEErrorEvent, SSEStatusEvent, SSETokenEvent


def estimate_tokens(text: str) -> int:
    """Fast character-based token estimate (~4 chars/token)."""
    return max(1, math.ceil(len(text) / 4)) if text else 0


def prune_history_to_budget(
    messages: Sequence[dict[str, Any]],
    context_window: int,
    prune_ratio: float = 0.8,
    reserve_tokens: int = 1024,
) -> list[ModelMessage]:
    """Prune older turns so prompt stays within 80% of the model context window."""
    budget = max(256, int(context_window * prune_ratio) - reserve_tokens)
    used = 0
    kept_reversed: list[ModelMessage] = []

    for msg in reversed(messages):
        content = str(msg.get("content", ""))
        cost = estimate_tokens(content) + 4
        if kept_reversed and used + cost > budget:
            break
        role = str(msg.get("role", "user"))
        if role == "user":
            kept_reversed.append(ModelRequest(parts=[UserPromptPart(content=content)]))
        elif role == "assistant":
            kept_reversed.append(ModelResponse(parts=[TextPart(content=content)]))
        used += cost

    kept = list(reversed(kept_reversed))
    total_turns = sum(
        1 for m in messages if str(m.get("role", "user")) in {"user", "assistant"}
    )
    if len(kept) < total_turns:
        kept.insert(
            0,
            ModelRequest(
                parts=[
                    UserPromptPart(
                        content="[Earlier conversation turns pruned to fit context budget]"
                    )
                ]
            ),
        )
    return kept


@dataclass(slots=True)
class RuntimeDeps:
    """Per-run context passed to Pydantic AI tools."""

    session_id: str
    task_run_id: str
    db: Database
    mcp_client: MCPClientManager
    event_queue: asyncio.Queue[ServerSentEvent | None]
    step_counter: list[int]
    chunks: list[str]
    unattended: bool = False


class _MCPPolicyToolset(AbstractToolset[RuntimeDeps]):
    """Exposes discovered MCP tools to Pydantic AI via the 3-tier HITL interceptor."""

    def __init__(self, mcp_client: MCPClientManager) -> None:
        self._mcp_client = mcp_client

    @property
    def id(self) -> str | None:
        return "liteagent-mcp"

    async def get_tools(
        self,
        ctx: RunContext[RuntimeDeps],
    ) -> dict[str, ToolsetTool[RuntimeDeps]]:
        tools: dict[str, ToolsetTool[RuntimeDeps]] = {}
        for spec in self._mcp_client.list_tools():
            if not spec.available or not spec.enabled:
                continue
            td = ToolDefinition(
                name=spec.name,
                description=f"[Tier {spec.risk_tier}] {spec.description}",
                parameters_json_schema=spec.input_schema,
            )
            tools[spec.name] = ToolsetTool(
                toolset=self,
                tool_def=td,
                max_retries=2,
                args_validator=spec.args_model.__pydantic_validator__,
            )
        return tools

    async def call_tool(
        self,
        name: str,
        tool_args: Any,
        ctx: RunContext[RuntimeDeps],
        tool: ToolsetTool[RuntimeDeps],
    ) -> str:
        deps = ctx.deps
        deps.step_counter[0] += 1
        raw_args = (
            tool_args.model_dump() if isinstance(tool_args, BaseModel) else dict(tool_args)
        )
        output, is_error = await deps.mcp_client.execute_with_policy(
            tool_name=name,
            raw_args=raw_args,
            task_run_id=deps.task_run_id,
            session_id=deps.session_id,
            step=deps.step_counter[0],
            emit_event=deps.event_queue.put,
            unattended=deps.unattended,
        )
        await deps.db.update_task_run(
            deps.task_run_id,
            status="running",
            step_count=deps.step_counter[0],
            state_json=json.dumps(
                {
                    "step": deps.step_counter[0],
                    "last_tool": name,
                    "is_error": is_error,
                    "partial_text_chars": sum(len(c) for c in deps.chunks),
                }
            ),
        )
        if is_error:
            raise ModelRetry(output)
        return output


class AgentRuntime:
    """Runs bounded Pydantic AI streaming tasks with cancellation and SQLite checkpoints."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        mcp_client: MCPClientManager,
        event_bus: SessionEventBus | None = None,
        model_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.mcp_client = mcp_client
        self.event_bus = event_bus or SessionEventBus()
        self.model_factory = model_factory
        self._active_tokens: dict[str, CancellationToken] = {}
        self._active_tasks: dict[str, asyncio.Task[None]] = {}
        self._model_cache: dict[str, Any] = {}
        self._provider: OpenAIProvider | None = None

    def cancel_task(self, task_run_id: str) -> bool:
        """Cancel an active task run immediately."""
        token = self._active_tokens.get(task_run_id)
        task = self._active_tasks.get(task_run_id)
        if token is None and task is None:
            return False
        if token is not None:
            token.cancel()
        if task is not None and not task.done():
            task.cancel()
        return True

    def cancel_all_tasks(self) -> int:
        """Cancel every active task run immediately (global emergency stop)."""
        ids = list(set(self._active_tokens.keys()) | set(self._active_tasks.keys()))
        cancelled = 0
        for tid in ids:
            if self.cancel_task(tid):
                cancelled += 1
        return cancelled

    def _build_model(self, model_name: str) -> Any:
        if self.model_factory is not None:
            return self.model_factory(model_name)
        cached = self._model_cache.get(model_name)
        if cached is not None:
            return cached
        if self._provider is None:
            self._provider = OpenAIProvider(
                base_url=self.settings.llm_base_url,
                api_key="local-unused",
            )
        model = OpenAIChatModel(model_name=model_name, provider=self._provider)
        self._model_cache[model_name] = model
        return model

    async def stream_chat(
        self,
        *,
        session_id: str,
        prompt: str,
        history_rows: Sequence[dict[str, Any]],
        model_name: str,
        system_prompt: str | None,
        max_steps: int,
        temperature: float,
        is_disconnected: Callable[[], Any],
        unattended: bool = False,
        image_attachments: Sequence[tuple[bytes, str]] | None = None,
        route_stage: str = "default",
        memory_context: Sequence[str] | None = None,
    ) -> AsyncIterator[ServerSentEvent]:
        """Run the Pydantic AI agent in a background task and yield SSE events."""
        t_start = time.monotonic()
        first_token_ms: float | None = None
        task_run_id = await self.db.create_task_run(
            session_id=session_id,
            status="running",
            state_json=json.dumps(
                {"model": model_name, "max_steps": max_steps, "unattended": unattended}
            ),
        )
        cancel_token = CancellationToken()
        self._active_tokens[task_run_id] = cancel_token

        mem_block = ""
        if memory_context:
            mem_lines = "\n".join(f"- {m}" for m in memory_context[:5])
            mem_block = f"\nUser long-term context:\n{mem_lines}\n"

        sys_text = (system_prompt or AUTONOMOUS_SYSTEM_INSTRUCTIONS) + mem_block
        prior_history = prune_history_to_budget(
            history_rows[:-1] if history_rows else [],
            context_window=self.settings.context_window,
            prune_ratio=self.settings.context_prune_ratio,
        )

        user_input: str | list[Any]
        if image_attachments:
            user_input = [
                prompt,
                *[BinaryContent(data=data, media_type=mime) for data, mime in image_attachments],
            ]
        else:
            user_input = prompt

        # Fast path: skip attaching 40+ MCP tool schemas on trivial greetings/acks.
        skip_tools = not image_attachments and is_trivial_greeting(prompt)
        toolset = (
            _MCPPolicyToolset(self.mcp_client)
            if (not skip_tools and self.mcp_client.list_tools())
            else None
        )
        agent: Agent[RuntimeDeps, str] = Agent(
            model=self._build_model(model_name),
            deps_type=RuntimeDeps,
            instructions=sys_text,
            retries=2,
            toolsets=[toolset] if toolset else [],
        )

        event_queue: asyncio.Queue[ServerSentEvent | None] = asyncio.Queue()
        step_counter = [0]
        chunks: list[str] = []
        deps = RuntimeDeps(
            session_id=session_id,
            task_run_id=task_run_id,
            db=self.db,
            mcp_client=self.mcp_client,
            event_queue=event_queue,
            step_counter=step_counter,
            chunks=chunks,
            unattended=unattended,
        )

        run_error: tuple[str, str] | None = None
        cancelled = False

        async def _run_agent_stream() -> None:
            nonlocal cancelled, first_token_ms
            async with agent.run_stream_events(
                user_input,
                message_history=prior_history,
                deps=deps,
                usage_limits=UsageLimits(request_limit=max_steps),
                cancellation_token=cancel_token,
                timeout=self.settings.task_timeout_seconds,
                model_settings={"temperature": temperature},
            ) as events:
                async for ev in events:
                    if await is_disconnected():
                        cancel_token.cancel()
                        cancelled = True
                        break
                    delta = ""
                    if isinstance(ev, PartStartEvent) and isinstance(ev.part, TextPart):
                        delta = ev.part.content
                    elif isinstance(ev, PartDeltaEvent) and isinstance(
                        ev.delta, TextPartDelta
                    ):
                        delta = ev.delta.content_delta
                    if delta:
                        if first_token_ms is None:
                            first_token_ms = round((time.monotonic() - t_start) * 1000.0, 2)
                        chunks.append(delta)
                        await event_queue.put(
                            ServerSentEvent(
                                event="token",
                                data=SSETokenEvent(delta=delta).model_dump(),
                            )
                        )

        async def _worker() -> None:
            nonlocal run_error, cancelled
            try:
                await event_queue.put(
                    ServerSentEvent(
                        event="status",
                        data=SSEStatusEvent(
                            task_run_id=task_run_id,
                            session_id=session_id,
                            stage="planning",
                            step=0,
                            model=model_name,
                            route=route_stage,
                        ).model_dump(),
                    )
                )
                await asyncio.wait_for(
                    _run_agent_stream(),
                    timeout=self.settings.task_timeout_seconds,
                )
            except asyncio.CancelledError:
                cancelled = True
            except TimeoutError:
                run_error = (
                    "task_timeout",
                    f"Task exceeded {self.settings.task_timeout_seconds}s timeout.",
                )
            except UsageLimitExceeded as exc:
                run_error = ("max_steps_exceeded", str(exc))
            except Exception as exc:
                if cancel_token.cancelled:
                    cancelled = True
                else:
                    run_error = ("agent_error", str(exc))
            finally:
                await event_queue.put(None)

        worker_task = asyncio.create_task(_worker())
        self._active_tasks[task_run_id] = worker_task
        try:
            while True:
                item = await event_queue.get()
                if item is None:
                    break
                self.event_bus.publish(session_id, item)
                yield item
                if await is_disconnected():
                    cancel_token.cancel()
                    cancelled = True
                    worker_task.cancel()
                    break
            await worker_task
        except asyncio.CancelledError:
            cancel_token.cancel()
            worker_task.cancel()
            cancelled = True
            try:
                await asyncio.shield(
                    self.db.update_task_run(
                        task_run_id,
                        status="cancelled",
                        step_count=step_counter[0],
                        state_json=json.dumps(
                            {"cancelled": True, "partial_text_chars": sum(len(c) for c in chunks)}
                        ),
                        completed=True,
                    )
                )
            except Exception:
                pass
            raise
        finally:
            self._active_tokens.pop(task_run_id, None)
            self._active_tasks.pop(task_run_id, None)

        full_text = "".join(chunks)
        if full_text:
            await self.db.add_message(
                session_id=session_id,
                role="assistant",
                content=full_text,
                token_count=estimate_tokens(full_text),
            )

        if cancel_token.cancelled:
            cancelled = True

        if run_error is not None:
            await self.db.update_task_run(
                task_run_id,
                status="failed",
                step_count=step_counter[0],
                state_json=json.dumps({"code": run_error[0], "error": run_error[1]}),
                completed=True,
            )
            err_ev = ServerSentEvent(
                event="error",
                data=SSEErrorEvent(
                    code=run_error[0],
                    message=run_error[1],
                    recoverable=True,
                ).model_dump(),
            )
            self.event_bus.publish(session_id, err_ev)
            yield err_ev
            done_err_ev = ServerSentEvent(
                event="done",
                data=SSEDoneEvent(
                    task_run_id=task_run_id,
                    session_id=session_id,
                    total_steps=step_counter[0],
                    status="failed",
                ).model_dump(),
            )
            self.event_bus.publish(session_id, done_err_ev)
            yield done_err_ev
            return

        final_status = "cancelled" if cancelled else "completed"
        total_ms = round((time.monotonic() - t_start) * 1000.0, 2)
        await self.db.update_task_run(
            task_run_id,
            status=final_status,
            step_count=step_counter[0],
            completed=True,
        )
        await self.db.record_run_metric(
            task_run_id=task_run_id,
            model=model_name,
            route_stage=route_stage,
            ttft_ms=first_token_ms,
            total_ms=total_ms,
            step_count=step_counter[0],
            first_attempt_valid=True,
        )
        if not cancelled:
            done_ev = ServerSentEvent(
                event="done",
                data=SSEDoneEvent(
                    task_run_id=task_run_id,
                    session_id=session_id,
                    total_steps=step_counter[0],
                    status=final_status,
                ).model_dump(),
            )
            self.event_bus.publish(session_id, done_ev)
            yield done_ev

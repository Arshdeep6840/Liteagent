"""Pydantic AI agent runtime with step limits, 180s timeout, and 80% context pruning."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from typing import Any

import httpx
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
from liteagent.agent.intent import IntentDecision, classify_intent
from liteagent.agent.mcp_client import MCPClientManager
from liteagent.api.models import resolve_cached_model_provider_id
from liteagent.config import Settings
from liteagent.control.planner import AUTONOMOUS_SYSTEM_INSTRUCTIONS
from liteagent.db import Database
from liteagent.perf import is_trivial_greeting
from liteagent.providers.registry import AIProviderRegistry
from liteagent.scheduler.notifications import NotificationService
from liteagent.schemas import SSEDoneEvent, SSEErrorEvent, SSEStatusEvent, SSETokenEvent
from liteagent.security import decrypt_secret, provider_auth_headers
from liteagent.telemetry import RequestTrace, get_telemetry_store, infer_provider
from liteagent.tools.execution import ToolExecutionService
from liteagent.tools.registry import ToolRegistry

_FAST_SYSTEM_PROMPT = (
    "You are LiteAgent, a fast, accurate, helpful local AI assistant. "
    "Answer only the user's latest message concisely and clearly."
)

_AGENT_TOOL_KEYWORDS_RE = re.compile(
    r"\b(?:create\s+(?:a\s+)?(?:file|folder|dir|directory|project|script)|"
    r"edit\s+(?:the\s+)?file|write\s+(?:to\s+)?(?:a\s+)?file|delete\s+|remove\s+(?:the\s+)?file|"
    r"rename\s+|move\s+(?:the\s+)?file|copy\s+(?:the\s+)?file|read\s+(?:the\s+)?file|"
    r"run\s+(?:a\s+)?(?:command|shell|script|cmd|powershell|bash|terminal|python)|"
    r"execute\s+|terminal|powershell|cmd\.exe|bash\b|screenshot|capture\s+screen|"
    r"click\b|double[- ]?click|mouse\b|keyboard\b|hotkey|type\s+text|browser\b|"
    r"navigate\s+to|kill\s+process|close\s+window|minimize\s+window|focus\s+window|"
    r"list\s+files|list\s+processes|list\s+windows|duplicate\s+files|install\s+|"
    r"uninstall\s+|adb\b|android\b|whatsapp\b|send\s+(?:a\s+)?message|reply\s+to|"
    r"fetch\s+(?:the\s+)?url|scrape\b|workspace\b)\b",
    re.IGNORECASE,
)


def should_use_fast_mode(
    prompt: str,
    intent_kind: str,
    has_images: bool,
) -> bool:
    """True when a request needs NO MCP tools and can run on zero-schema FAST MODE."""
    if has_images:
        return False
    if is_trivial_greeting(prompt):
        return True
    if intent_kind != "general":
        return False
    return not bool(_AGENT_TOOL_KEYWORDS_RE.search(prompt))


def estimate_tokens(text: str) -> int:
    """Fast character-based token estimate (~4 chars/token)."""
    return max(1, math.ceil(len(text) / 4)) if text else 0


_FOLLOWUP_RE = re.compile(
    r"\b(?:it|its|that|this|those|these|them|above|previous|earlier|again|same|"
    r"follow[- ]?up|more details|explain more|what about|and also|also|"
    r"just|remember|told|said|gave|mentioned|last|before|code\s+word)\b",
    re.IGNORECASE,
)


def is_standalone_query(prompt: str) -> bool:
    """True when the prompt doesn't reference prior conversation turns."""
    text = (prompt or "").strip()
    if not text:
        return True
    return not bool(_FOLLOWUP_RE.search(text))


def prune_history_to_budget(
    messages: Sequence[dict[str, Any]],
    context_window: int,
    prune_ratio: float = 0.8,
    reserve_tokens: int = 1024,
) -> list[ModelMessage]:
    """Prune older turns within 80% budget and drop orphaned trailing user prompts.

    Prevents unanswered/stopped earlier user messages from merging with the current
    turn when sent to small local models.
    """
    # Drop trailing user messages that have no assistant reply after them so two
    # separate user requests are never concatenated into one prompt.
    cleaned = list(messages)
    while cleaned and str(cleaned[-1].get("role", "")) == "user":
        cleaned.pop()

    # Keep only properly paired turns (skip consecutive unanswered user rows).
    paired: list[dict[str, Any]] = []
    for row in cleaned:
        role = str(row.get("role", "user"))
        if role not in {"user", "assistant"}:
            continue
        if role == "user" and paired and str(paired[-1].get("role")) == "user":
            paired[-1] = row
        else:
            paired.append(row)

    budget = max(256, int(context_window * prune_ratio) - reserve_tokens)
    used = 0
    kept_reversed: list[ModelMessage] = []

    for msg in reversed(paired):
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
    total_turns = len(paired)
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
    owner_id: str = "local-owner"
    tool_service: ToolExecutionService | None = None


class _MCPPolicyToolset(AbstractToolset[RuntimeDeps]):
    """Exposes discovered MCP tools to Pydantic AI via the 3-tier HITL interceptor."""

    def __init__(
        self,
        mcp_client: MCPClientManager,
        allowed_tools: frozenset[str] | None = None,
    ) -> None:
        self._mcp_client = mcp_client
        self._allowed_tools = allowed_tools
        self._tool_def_cache: dict[str, ToolDefinition] = {}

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
            if self._allowed_tools is not None and spec.name not in self._allowed_tools:
                continue
            td = self._tool_def_cache.get(spec.name)
            if td is None:
                td = ToolDefinition(
                    name=spec.name,
                    description=f"[Tier {spec.risk_tier}] {spec.description}",
                    parameters_json_schema=spec.input_schema,
                )
                self._tool_def_cache[spec.name] = td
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
        raw_args = tool_args.model_dump() if isinstance(tool_args, BaseModel) else dict(tool_args)
        output, is_error = await deps.mcp_client.execute_with_policy(
            tool_name=name,
            raw_args=raw_args,
            task_run_id=deps.task_run_id,
            session_id=deps.session_id,
            step=deps.step_counter[0],
            emit_event=deps.event_queue.put,
            unattended=deps.unattended,
            owner_id=deps.owner_id,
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


class _RegistryPolicyToolset(AbstractToolset[RuntimeDeps]):
    """Exposes model-independent built-in tools through the central policy service."""

    def __init__(
        self,
        registry: ToolRegistry,
        allowed_tools: frozenset[str] | None = None,
    ) -> None:
        self._registry = registry
        self._allowed_tools = allowed_tools

    @property
    def id(self) -> str | None:
        return "liteagent-builtin"

    async def get_tools(
        self,
        ctx: RunContext[RuntimeDeps],
    ) -> dict[str, ToolsetTool[RuntimeDeps]]:
        tools: dict[str, ToolsetTool[RuntimeDeps]] = {}
        for definition in self._registry.enabled_tools():
            if self._allowed_tools is not None and definition.name not in self._allowed_tools:
                continue
            td = ToolDefinition(
                name=definition.name,
                description=f"[Tier {definition.risk_tier}] {definition.description}",
                parameters_json_schema=definition.json_schema(),
            )
            tools[definition.name] = ToolsetTool(
                toolset=self,
                tool_def=td,
                max_retries=2,
                args_validator=definition.args_model.__pydantic_validator__,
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
        if deps.tool_service is None:
            raise ModelRetry("Built-in tool execution service is unavailable.")
        raw_args = tool_args.model_dump() if isinstance(tool_args, BaseModel) else dict(tool_args)
        result = await deps.tool_service.execute(
            tool_name=name,
            raw_args=raw_args,
            owner_id=deps.owner_id,
            session_id=deps.session_id,
            task_run_id=deps.task_run_id,
            step=deps.step_counter[0],
            emit_event=deps.event_queue.put,
            unattended=deps.unattended,
            device_id="hub",
        )
        await deps.db.update_task_run(
            deps.task_run_id,
            status="running",
            step_count=deps.step_counter[0],
            state_json=json.dumps(
                {
                    "step": deps.step_counter[0],
                    "last_tool": name,
                    "is_error": not result.ok,
                    "partial_text_chars": sum(len(c) for c in deps.chunks),
                }
            ),
        )
        if not result.ok:
            raise ModelRetry(result.output)
        return result.output


class AgentRuntime:
    """Runs bounded Pydantic AI streaming tasks with cancellation and SQLite checkpoints."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        mcp_client: MCPClientManager,
        event_bus: SessionEventBus | None = None,
        model_factory: Callable[[str], Any] | None = None,
        notifications: NotificationService | None = None,
        tool_registry: ToolRegistry | None = None,
        tool_service: ToolExecutionService | None = None,
        provider_registry: AIProviderRegistry | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.mcp_client = mcp_client
        self.event_bus = event_bus or SessionEventBus()
        self.model_factory = model_factory
        self.notifications = notifications or NotificationService(
            event_bus=self.event_bus,
            ntfy_url=settings.ntfy_url,
            db=db,
        )
        self.tool_registry = tool_registry
        self.tool_service = tool_service
        self.provider_registry = provider_registry
        self._active_tokens: dict[str, CancellationToken] = {}
        self._active_tasks: dict[str, asyncio.Task[None]] = {}
        self._model_cache: dict[str, Any] = {}
        self._provider: OpenAIProvider | None = None
        self._endpoint_providers: dict[tuple[str, str], OpenAIProvider] = {}
        self._fast_http: httpx.AsyncClient | None = None
        self._endpoint_http: dict[tuple[str, str], httpx.AsyncClient] = {}

    async def _safe_notify(self, coro: Any) -> None:
        """Isolate notification delivery failures from AI task execution."""
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def _notify_completion(
        self,
        *,
        owner_id: str,
        session_id: str,
        task_run_id: str,
        status: str,
        preview: str = "",
        route: str = "default",
        tools_used: bool = False,
        error: str = "",
    ) -> None:
        try:
            if status == "completed":
                if tools_used:
                    await self._safe_notify(
                        self.notifications.notify_task_completed(
                            owner_id=owner_id,
                            session_id=session_id,
                            task_run_id=task_run_id,
                            title="Agent workflow completed",
                            summary=preview,
                            route=route,
                            metadata={"tools_used": True},
                        )
                    )
                else:
                    await self._safe_notify(
                        self.notifications.notify_chat_completed(
                            owner_id=owner_id,
                            session_id=session_id,
                            task_run_id=task_run_id,
                            preview=preview,
                            route=route,
                        )
                    )
            elif status == "failed":
                await self._safe_notify(
                    self.notifications.notify_task_failed(
                        owner_id=owner_id,
                        session_id=session_id,
                        task_run_id=task_run_id,
                        summary=preview or error,
                        error=error,
                    )
                )
            elif status == "cancelled":
                await self._safe_notify(
                    self.notifications.notify_task_cancelled(
                        owner_id=owner_id,
                        session_id=session_id,
                        task_run_id=task_run_id,
                    )
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def _resolve_model_endpoint(
        self,
        model_name: str,
    ) -> tuple[str, str, str, str, str]:
        """Resolve (base_url, api_key, provider_type, provider_label, actual_model_name)."""
        master_secret = self.settings.api_token.get_secret_value()
        provider_row: dict[str, Any] | None = None
        actual_model = model_name

        if "::" in model_name:
            pid, raw_name = model_name.split("::", 1)
            row = await self.db.get_provider_with_secret(pid)
            if row is not None and row.get("enabled"):
                provider_row = row
                actual_model = raw_name

        if provider_row is None:
            bound = await self.db.resolve_model_provider(model_name)
            if bound is not None:
                provider_row = bound
                actual_model = str(bound.get("model_name") or model_name)

        if provider_row is None:
            cached_pid = resolve_cached_model_provider_id(model_name)
            if cached_pid:
                row = await self.db.get_provider_with_secret(cached_pid)
                if row is not None and row.get("enabled"):
                    provider_row = row

        if provider_row is not None:
            base_url = str(provider_row["base_url"]).rstrip("/")
            api_key = decrypt_secret(
                str(provider_row.get("api_key_encrypted") or ""),
                master_secret,
            ) or "local-unused"
            ptype = str(provider_row.get("provider_type") or "openai_compat")
            plabel = str(provider_row.get("name") or ptype)
            return base_url, api_key, ptype, plabel, actual_model

        default_url = self.settings.llm_base_url.rstrip("/")
        return (
            default_url,
            self.settings.resolved_llm_api_key,
            "ollama" if "11434" in default_url.lower() else "openai_compat",
            infer_provider(default_url),
            actual_model,
        )

    def _get_fast_http(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        provider_type: str = "openai_compat",
    ) -> httpx.AsyncClient:
        default_url = self.settings.llm_base_url.rstrip("/")
        target_url = (base_url or default_url).rstrip("/")
        target_key = (api_key or self.settings.resolved_llm_api_key).strip() or "local-unused"
        if target_url == default_url and target_key == self.settings.resolved_llm_api_key:
            if self._fast_http is None or self._fast_http.is_closed:
                self._fast_http = httpx.AsyncClient(
                    base_url=default_url,
                    headers=self.settings.llm_auth_headers,
                    timeout=httpx.Timeout(self.settings.task_timeout_seconds, connect=5.0),
                    limits=httpx.Limits(max_connections=20, max_keepalive_connections=12),
                )
            return self._fast_http
        key_hash = hashlib.sha256(target_key.encode("utf-8")).hexdigest()[:16]
        cache_key = (target_url, key_hash)
        client = self._endpoint_http.get(cache_key)
        if client is None or client.is_closed:
            headers = provider_auth_headers(provider_type, target_key)
            client = httpx.AsyncClient(
                base_url=target_url,
                headers=headers,
                timeout=httpx.Timeout(self.settings.task_timeout_seconds, connect=5.0),
                limits=httpx.Limits(max_connections=12, max_keepalive_connections=6),
            )
            self._endpoint_http[cache_key] = client
        return client

    async def close(self) -> None:
        """Close pooled HTTP client connections cleanly."""
        if self._fast_http is not None and not self._fast_http.is_closed:
            await self._fast_http.aclose()
        for client in self._endpoint_http.values():
            if not client.is_closed:
                await client.aclose()
        self._endpoint_http.clear()

    async def _stream_fast_mode(
        self,
        *,
        task_run_id: str,
        session_id: str,
        prompt: str,
        prior_history: Sequence[dict[str, Any]],
        model_name: str,
        system_prompt: str | None,
        temperature: float,
        cancel_token: CancellationToken,
        is_disconnected: Callable[[], Any],
        trace: RequestTrace,
        t_start: float,
        memory_context: Sequence[str] | None = None,
        owner_id: str = "local-owner",
        unattended: bool = False,
    ) -> AsyncIterator[ServerSentEvent]:
        """Direct keep-alive streaming path with ZERO MCP tool schemas (sub-second TTFT)."""
        trace.exec_mode = "fast"
        trace.llm_calls = 1
        t_prompt = time.perf_counter()
        sys_content = (system_prompt or _FAST_SYSTEM_PROMPT).strip()
        if memory_context:
            sys_content += "\nContext:\n" + "\n".join(f"- {m}" for m in memory_context[:3])
        messages: list[dict[str, str]] = [{"role": "system", "content": sys_content}]
        # Keep compact recent paired context (<= 6 messages, <= 2400 chars) so follow-ups
        # always retain conversation memory with negligible prefill latency.
        cleaned = [r for r in prior_history if str(r.get("role")) in {"user", "assistant"}]
        while cleaned and str(cleaned[-1].get("role")) == "user":
            cleaned.pop()
        recent_turns: list[dict[str, str]] = []
        used_chars = 0
        for r in reversed(cleaned[-6:]):
            c = str(r.get("content", ""))
            if recent_turns and used_chars + len(c) > 2400:
                break
            recent_turns.append({"role": str(r["role"]), "content": c})
            used_chars += len(c)
        messages.extend(reversed(recent_turns))
        messages.append({"role": "user", "content": prompt})
        trace.prompt_ms = round((time.perf_counter() - t_prompt) * 1000.0, 2)

        ep_url, ep_key, ep_type, ep_label, actual_model = await self._resolve_model_endpoint(
            model_name
        )
        trace.provider = ep_label
        body: dict[str, Any] = {
            "model": actual_model,
            "messages": messages,
            "stream": True,
            "temperature": temperature,
        }
        if self.settings.disable_thinking and "qwen3" in actual_model.lower():
            body["reasoning_effort"] = "none"

        yield ServerSentEvent(
            event="status",
            data=SSEStatusEvent(
                task_run_id=task_run_id,
                session_id=session_id,
                stage="planning",
                step=0,
                model=model_name,
                route="fast",
            ).model_dump(),
        )

        client = self._get_fast_http(base_url=ep_url, api_key=ep_key, provider_type=ep_type)
        chunks: list[str] = []
        t_llm_start = time.perf_counter()
        first_tok_at: float | None = None
        run_error: tuple[str, str] | None = None
        cancelled = False

        try:
            async with client.stream("POST", "/chat/completions", json=body) as resp:
                resp.raise_for_status()
                async for raw in resp.aiter_lines():
                    if cancel_token.cancelled or await is_disconnected():
                        cancel_token.cancel()
                        cancelled = True
                        break
                    if not raw or not raw.startswith("data:"):
                        continue
                    data_str = raw[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        payload = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    choices = payload.get("choices") or []
                    if not choices:
                        continue
                    delta = (choices[0].get("delta") or {}).get("content") or ""
                    if delta:
                        now = time.perf_counter()
                        if first_tok_at is None:
                            first_tok_at = now
                            trace.ttft_ms = round((now - t_start) * 1000.0, 2)
                        chunks.append(delta)
                        ev = ServerSentEvent(
                            event="token",
                            data=SSETokenEvent(delta=delta).model_dump(),
                        )
                        self.event_bus.publish(session_id, ev)
                        yield ev
        except httpx.TimeoutException as exc:
            run_error = ("task_timeout", f"Model request timed out: {exc}")
        except asyncio.CancelledError:
            cancelled = True
        except Exception as exc:
            if cancel_token.cancelled:
                cancelled = True
            else:
                run_error = ("agent_error", str(exc))
        finally:
            t_llm_end = time.perf_counter()
            trace.llm_ms = round((t_llm_end - t_llm_start) * 1000.0, 2)
            if first_tok_at is not None:
                trace.generation_ms = round((t_llm_end - first_tok_at) * 1000.0, 2)
            self._active_tokens.pop(task_run_id, None)

        full_text = "".join(chunks)
        trace.output_tokens = estimate_tokens(full_text)
        if full_text:
            await self.db.add_message(
                session_id=session_id,
                role="assistant",
                content=full_text,
                token_count=trace.output_tokens,
            )

        if run_error is not None:
            st = "timeout" if run_error[0] == "task_timeout" else "error"
            get_telemetry_store().record(trace.finalize(t_start=t_start, status=st))
            await self.db.update_task_run(
                task_run_id,
                status="failed",
                step_count=0,
                state_json=json.dumps({"code": run_error[0], "error": run_error[1]}),
                completed=True,
            )
            if not unattended:
                await self._notify_completion(
                    owner_id=owner_id,
                    session_id=session_id,
                    task_run_id=task_run_id,
                    status="failed",
                    preview=run_error[1],
                    route="fast",
                    error=run_error[1],
                )
            yield ServerSentEvent(
                event="error",
                data=SSEErrorEvent(
                    code=run_error[0], message=run_error[1], recoverable=True
                ).model_dump(),
            )
            yield ServerSentEvent(
                event="done",
                data=SSEDoneEvent(
                    task_run_id=task_run_id,
                    session_id=session_id,
                    total_steps=0,
                    status="failed",
                ).model_dump(),
            )
            return

        final_status = "cancelled" if cancelled else "completed"
        finalized = trace.finalize(
            t_start=t_start,
            status="cancelled" if cancelled else "ok",
        )
        get_telemetry_store().record(finalized)
        await self.db.update_task_run(
            task_run_id,
            status=final_status,
            step_count=0,
            completed=True,
        )
        await self.db.record_run_metric(
            task_run_id=task_run_id,
            model=model_name,
            route_stage="fast",
            ttft_ms=trace.ttft_ms,
            total_ms=trace.total_ms,
            step_count=0,
            first_attempt_valid=True,
        )
        if not unattended:
            await self._notify_completion(
                owner_id=owner_id,
                session_id=session_id,
                task_run_id=task_run_id,
                status=final_status,
                preview=full_text,
                route="fast",
            )
        if not cancelled:
            done_ev = ServerSentEvent(
                event="done",
                data=SSEDoneEvent(
                    task_run_id=task_run_id,
                    session_id=session_id,
                    total_steps=0,
                    status=final_status,
                ).model_dump(),
            )
            self.event_bus.publish(session_id, done_ev)
            yield done_ev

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

    def _build_model(
        self,
        model_name: str,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
    ) -> Any:
        if self.model_factory is not None:
            return self.model_factory(model_name)
        default_url = self.settings.llm_base_url.rstrip("/")
        target_url = (base_url or default_url).rstrip("/")
        target_key = (api_key or self.settings.resolved_llm_api_key).strip() or "local-unused"
        is_default = (
            target_url == default_url and target_key == self.settings.resolved_llm_api_key
        )
        key_hash = hashlib.sha256(target_key.encode("utf-8")).hexdigest()[:16]
        cache_key = f"{target_url}|{key_hash}|{model_name}"
        cached = self._model_cache.get(cache_key)
        if cached is not None:
            return cached
        if is_default and self.provider_registry is not None:
            built = self.provider_registry.build_chat_model(model_name)
            if built is not None:
                self._model_cache[cache_key] = built
                return built
        ep_key = (target_url, key_hash)
        provider = self._endpoint_providers.get(ep_key)
        if provider is None:
            provider = OpenAIProvider(base_url=target_url, api_key=target_key)
            self._endpoint_providers[ep_key] = provider
        model = OpenAIChatModel(model_name=model_name, provider=provider)
        self._model_cache[cache_key] = model
        return model

    async def _finish_direct_reply(
        self,
        *,
        task_run_id: str,
        session_id: str,
        model_name: str,
        route: str,
        reply: str,
        step_count: int = 0,
        status: str = "completed",
        state_extra: dict[str, Any] | None = None,
        owner_id: str = "local-owner",
        unattended: bool = False,
    ) -> AsyncIterator[ServerSentEvent]:
        await self.db.add_message(
            session_id=session_id,
            role="assistant",
            content=reply,
            token_count=estimate_tokens(reply),
        )
        await self.db.update_task_run(
            task_run_id,
            status=status,
            step_count=step_count,
            state_json=json.dumps(state_extra or {"route": route}),
            completed=True,
        )
        if not unattended:
            await self._notify_completion(
                owner_id=owner_id,
                session_id=session_id,
                task_run_id=task_run_id,
                status="failed" if status == "failed" else "completed",
                preview=reply,
                route=route,
                tools_used=step_count > 0,
            )
        self._active_tokens.pop(task_run_id, None)
        yield ServerSentEvent(
            event="status",
            data=SSEStatusEvent(
                task_run_id=task_run_id,
                session_id=session_id,
                stage="planning",
                step=step_count,
                model=model_name,
                route=route,
            ).model_dump(),
        )
        yield ServerSentEvent(
            event="token",
            data=SSETokenEvent(delta=reply).model_dump(),
        )
        yield ServerSentEvent(
            event="done",
            data=SSEDoneEvent(
                task_run_id=task_run_id,
                session_id=session_id,
                total_steps=step_count,
                status=status,
            ).model_dump(),
        )

    async def _stream_whatsapp_message_flow(
        self,
        *,
        intent: IntentDecision,
        task_run_id: str,
        session_id: str,
        model_name: str,
        all_tools: Sequence[Any],
        unattended: bool,
        owner_id: str = "local-owner",
    ) -> AsyncIterator[ServerSentEvent]:
        """Execute WhatsApp contact resolution -> Tier 2 HITL send without LLM rewriting."""
        resolve_ready = any(
            t.name == "whatsapp_resolve_contact" and t.available and t.enabled for t in all_tools
        )
        send_ready = any(
            t.name == "whatsapp_send_message" and t.available and t.enabled for t in all_tools
        )
        recipient = (intent.recipient or "").strip()
        exact_msg = (intent.message_text or "").strip()

        if not (resolve_ready and send_ready):
            reply = (
                "The WhatsApp integration (`whatsapp_bridge`) is currently unavailable or "
                "disabled in LiteAgent. I did not send any message. Enable **whatsapp_bridge** "
                "in the MCP panel and try again."
            )
            async for ev in self._finish_direct_reply(
                task_run_id=task_run_id,
                session_id=session_id,
                model_name=model_name,
                route="message",
                reply=reply,
                state_extra={"intent": "message", "whatsapp_available": False},
                owner_id=owner_id,
                unattended=unattended,
            ):
                yield ev
            return

        if not exact_msg:
            reply = f"What exact message would you like to send to **{recipient}** on WhatsApp?"
            async for ev in self._finish_direct_reply(
                task_run_id=task_run_id,
                session_id=session_id,
                model_name=model_name,
                route="message",
                reply=reply,
                state_extra={"intent": "message", "awaiting": "message_text"},
                owner_id=owner_id,
                unattended=unattended,
            ):
                yield ev
            return

        emitted: asyncio.Queue[ServerSentEvent] = asyncio.Queue()

        async def _emit(ev: ServerSentEvent) -> None:
            self.event_bus.publish(session_id, ev)
            await emitted.put(ev)

        yield ServerSentEvent(
            event="status",
            data=SSEStatusEvent(
                task_run_id=task_run_id,
                session_id=session_id,
                stage="calling_tool",
                step=1,
                model=model_name,
                route="message",
            ).model_dump(),
        )

        # If the user already included a phone number (e.g. "Raman (+91 79863 44044)"),
        # skip contact lookup ambiguity and go straight to Tier 2 HITL send!
        if intent.recipient_phone:
            contact = {
                "name": recipient,
                "phone": intent.recipient_phone,
            }
        else:
            # Step 1: Tier 0 contact resolution (read-only).
            res_out, res_err = await self.mcp_client.execute_with_policy(
                tool_name="whatsapp_resolve_contact",
                raw_args={"name": recipient},
                task_run_id=task_run_id,
                session_id=session_id,
                step=1,
                emit_event=_emit,
                unattended=unattended,
                owner_id=owner_id,
            )
            while not emitted.empty():
                yield emitted.get_nowait()

            try:
                lookup = (
                    json.loads(res_out)
                    if not res_err
                    else {"status": "unavailable", "reason": res_out}
                )
            except Exception:
                lookup = {"status": "unavailable", "reason": res_out}

            lstatus = lookup.get("status")
            if lstatus == "ambiguous":
                matches = lookup.get("matches") or []
                lines = "\n".join(
                    f"- **{m.get('name')}** ({m.get('phone')}) — *{m.get('source', 'contacts')}*"
                    for m in matches
                )
                reply = (
                    f"Multiple contacts match **{recipient}**. Please specify which contact you "
                    f"want to message with:\n> {exact_msg}\n\n{lines}"
                )
                async for ev in self._finish_direct_reply(
                    task_run_id=task_run_id,
                    session_id=session_id,
                    model_name=model_name,
                    route="message",
                    reply=reply,
                    step_count=1,
                    state_extra={"intent": "message", "status": "ambiguous"},
                    owner_id=owner_id,
                    unattended=unattended,
                ):
                    yield ev
                return

            if lstatus != "resolved":
                reason = lookup.get("reason") or f"Could not resolve contact '{recipient}'."
                reply = (
                    f"Could not find or access a unique WhatsApp contact for **{recipient}**: "
                    f"{reason}\n\n"
                    f"Your exact message was preserved and **NOT** sent:\n> {exact_msg}\n\n"
                    "Provide the recipient's phone number (e.g. with country code) or add them "
                    "to `data/contacts.json` / connect your Android phone via ADB."
                )
                async for ev in self._finish_direct_reply(
                    task_run_id=task_run_id,
                    session_id=session_id,
                    model_name=model_name,
                    route="message",
                    reply=reply,
                    step_count=1,
                    state_extra={"intent": "message", "status": lstatus},
                    owner_id=owner_id,
                    unattended=unattended,
                ):
                    yield ev
                return

            contact = lookup["contact"]
        # Step 2: Tier 2 HITL confirmation & dispatch with exact verbatim message.
        # Stream approval_required events immediately while execute_with_policy waits.
        send_task = asyncio.create_task(
            self.mcp_client.execute_with_policy(
                tool_name="whatsapp_send_message",
                raw_args={
                    "recipient": contact["name"],
                    "phone": contact["phone"],
                    "message": exact_msg,
                },
                task_run_id=task_run_id,
                session_id=session_id,
                step=2,
                emit_event=_emit,
                unattended=unattended,
                owner_id=owner_id,
            )
        )
        while not send_task.done():
            try:
                ev = await asyncio.wait_for(emitted.get(), timeout=0.15)
                yield ev
            except TimeoutError:
                continue
        send_out, send_err = await send_task
        while not emitted.empty():
            yield emitted.get_nowait()

        if send_err:
            reply = (
                f"WhatsApp message to **{contact['name']}** ({contact['phone']}) was **NOT** "
                f"sent: {send_out}\n\nPreserved message:\n> {exact_msg}"
            )
            final_status = "failed"
        else:
            try:
                result = json.loads(send_out)
            except Exception:
                result = {"status": "unknown", "raw": send_out}
            rstatus = result.get("status")
            if rstatus == "prepared_in_whatsapp":
                reply = (
                    f"**Opened WhatsApp on your connected Android device** for "
                    f"**{contact['name']}** ({contact['phone']}) with your exact message "
                    f"pre-filled:\n> {exact_msg}\n\n"
                    "Tap **Send** in WhatsApp to complete delivery "
                    "(not yet marked delivered)."
                )
                final_status = "completed"
            elif rstatus == "prepared_in_whatsapp_web":
                reply = (
                    f"**Opened WhatsApp Web** for **{contact['name']}** ({contact['phone']}) "
                    f"with your exact message pre-filled:\n> {exact_msg}\n\n"
                    "Tap **Send** in WhatsApp Web to complete delivery "
                    "(not yet marked delivered)."
                )
                final_status = "completed"
            else:
                reason = result.get("reason") or send_out
                reply = (
                    f"Message to **{contact['name']}** ({contact['phone']}) was **NOT** sent: "
                    f"{reason}\n\nPreserved message:\n> {exact_msg}"
                )
                final_status = "failed"

        await self.db.add_message(
            session_id=session_id,
            role="assistant",
            content=reply,
            token_count=estimate_tokens(reply),
        )
        await self.db.update_task_run(
            task_run_id,
            status=final_status,
            step_count=2,
            state_json=json.dumps({"intent": "message", "recipient": contact["name"]}),
            completed=True,
        )
        if not unattended:
            await self._notify_completion(
                owner_id=owner_id,
                session_id=session_id,
                task_run_id=task_run_id,
                status=final_status,
                preview=reply,
                route="message",
                tools_used=True,
                error="" if final_status == "completed" else send_out,
            )
        self._active_tokens.pop(task_run_id, None)
        yield ServerSentEvent(
            event="token",
            data=SSETokenEvent(delta=reply).model_dump(),
        )
        yield ServerSentEvent(
            event="done",
            data=SSEDoneEvent(
                task_run_id=task_run_id,
                session_id=session_id,
                total_steps=2,
                status=final_status,
            ).model_dump(),
        )

    async def _stream_news_flow(
        self,
        *,
        intent: IntentDecision,
        raw_prompt: str,
        task_run_id: str,
        session_id: str,
        model_name: str,
        all_tools: Sequence[Any],
        unattended: bool,
        owner_id: str,
        trace: RequestTrace,
        t_start: float,
    ) -> AsyncIterator[ServerSentEvent]:
        """Execute verified search_news deterministically (zero hallucination, full HITL)."""
        news_ready = any(
            t.name == "search_news" and t.available and t.enabled for t in all_tools
        )
        if not news_ready:
            reply = (
                "News search (`search_news`) is currently unavailable or disabled in LiteAgent. "
                "I did not fabricate any headlines or substitute generic news website links. "
                "Enable **web_search** in the MCP panel and try again."
            )
            async for ev in self._finish_direct_reply(
                task_run_id=task_run_id,
                session_id=session_id,
                model_name=model_name,
                route="news",
                reply=reply,
                state_extra={"intent": "news", "search_news_available": False},
                owner_id=owner_id,
                unattended=unattended,
            ):
                yield ev
            return

        # Clean conversational filler so DDGS News receives a focused topic/location query.
        query = intent.web_query or raw_prompt
        query = re.sub(
            r"^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:give\s+me|show\s+me|tell\s+me|"
            r"get\s+me|fetch|bring\s+me|what(?:'s|\s+is|\s+are))\s+(?:the\s+)?",
            "",
            query,
            flags=re.IGNORECASE,
        )
        query = re.sub(
            r"\b(?:with\s+actual\s+headlines(?:\s+and\s+sources)?|"
            r"with\s+sources(?:\s+and\s+links)?|today'?s|right\s+now)\b",
            "",
            query,
            flags=re.IGNORECASE,
        )
        query = re.sub(r"\s+", " ", query).strip(" ?!.,") or "latest news"

        emitted: asyncio.Queue[ServerSentEvent] = asyncio.Queue()

        async def _emit(ev: ServerSentEvent) -> None:
            self.event_bus.publish(session_id, ev)
            await emitted.put(ev)

        yield ServerSentEvent(
            event="status",
            data=SSEStatusEvent(
                task_run_id=task_run_id,
                session_id=session_id,
                stage="calling_tool",
                step=1,
                model=model_name,
                route="news",
            ).model_dump(),
        )

        t_tool = time.perf_counter()
        news_task = asyncio.create_task(
            self.mcp_client.execute_with_policy(
                tool_name="search_news",
                raw_args={"query": query, "max_results": 5, "timelimit": "d"},
                task_run_id=task_run_id,
                session_id=session_id,
                step=1,
                emit_event=_emit,
                unattended=unattended,
                owner_id=owner_id,
            )
        )
        while not news_task.done():
            try:
                ev = await asyncio.wait_for(emitted.get(), timeout=0.15)
                yield ev
            except TimeoutError:
                continue
        out_raw, is_err = await news_task
        tool_ms = (time.perf_counter() - t_tool) * 1000.0
        trace.tool_ms = round(tool_ms, 2)
        trace.exec_mode = "news_direct"
        trace.llm_calls = 0
        trace.tool_timings = [
            {"tool_name": "search_news", "duration_ms": round(tool_ms, 1), "ok": not is_err}
        ]
        while not emitted.empty():
            yield emitted.get_nowait()

        if is_err:
            reply = (
                f"Could not run verified news search for **{query}**: {out_raw}\n\n"
                "I did not invent any headlines or substitute generic news website links."
            )
            final_status = "failed"
        else:
            # Strip untrusted wrapper tags cleanly for display (raw data only, no LLM rewrite).
            clean = re.sub(
                r'^\[UNTRUSTED_EXTERNAL_CONTENT[^\]]*\]\s*|\s*\[/UNTRUSTED_EXTERNAL_CONTENT\]$',
                "",
                out_raw.strip(),
            ).strip()
            reply = f"## News Results — {query}\n\n{clean}"
            final_status = "completed"

        trace.ttft_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        trace.output_tokens = estimate_tokens(reply)
        get_telemetry_store().record(
            trace.finalize(t_start=t_start, status="ok" if final_status == "completed" else "error")
        )
        await self.db.add_message(
            session_id=session_id,
            role="assistant",
            content=reply,
            token_count=trace.output_tokens,
        )
        await self.db.update_task_run(
            task_run_id,
            status=final_status,
            step_count=1,
            state_json=json.dumps({"intent": "news", "query": query}),
            completed=True,
        )
        await self.db.record_run_metric(
            task_run_id=task_run_id,
            model=model_name,
            route_stage="news",
            ttft_ms=trace.ttft_ms,
            total_ms=trace.total_ms,
            step_count=1,
            first_attempt_valid=final_status == "completed",
        )
        if not unattended:
            await self._notify_completion(
                owner_id=owner_id,
                session_id=session_id,
                task_run_id=task_run_id,
                status="failed" if final_status == "failed" else "completed",
                preview=reply,
                route="news",
                tools_used=True,
                error="" if final_status == "completed" else out_raw,
            )
        self._active_tokens.pop(task_run_id, None)
        yield ServerSentEvent(
            event="token",
            data=SSETokenEvent(delta=reply).model_dump(),
        )
        yield ServerSentEvent(
            event="done",
            data=SSEDoneEvent(
                task_run_id=task_run_id,
                session_id=session_id,
                total_steps=1,
                status=final_status,
            ).model_dump(),
        )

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
        owner_id: str = "local-owner",
    ) -> AsyncIterator[ServerSentEvent]:
        """Run the Pydantic AI agent in a background task and yield SSE events."""
        t_start = time.perf_counter()
        first_token_ms: float | None = None
        trace = RequestTrace(
            model=model_name,
            provider=infer_provider(self.settings.llm_base_url),
        )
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

        # Classify natural-language intent (with typo normalization) and scope exposed tools.
        t_intent = time.perf_counter()
        intent_decision = classify_intent(prompt) if not image_attachments else None
        trace.intent_ms = round((time.perf_counter() - t_intent) * 1000.0, 2)
        trace.intent = intent_decision.intent if intent_decision is not None else "vision"

        # FAST MODE: zero tool schemas, pooled keep-alive streaming (sub-second TTFT!).
        if (
            self.model_factory is None
            and should_use_fast_mode(prompt, trace.intent, bool(image_attachments))
        ):
            async for ev in self._stream_fast_mode(
                task_run_id=task_run_id,
                session_id=session_id,
                prompt=prompt,
                prior_history=history_rows[:-1] if history_rows else [],
                model_name=model_name,
                system_prompt=system_prompt,
                temperature=temperature,
                cancel_token=cancel_token,
                is_disconnected=is_disconnected,
                trace=trace,
                t_start=t_start,
                memory_context=memory_context,
                owner_id=owner_id,
                unattended=unattended,
            ):
                yield ev
            return

        t_mcp = time.perf_counter()
        all_tools = self.mcp_client.list_tools()
        trace.mcp_prep_ms = round((time.perf_counter() - t_mcp) * 1000.0, 2)
        web_search_ready = any(
            t.name in {"search_web", "search_news"} and t.available and t.enabled
            for t in all_tools
        )
        rag_ready = any(
            t.name == "search_knowledge_base" and t.available and t.enabled for t in all_tools
        )
        _router_stages = {"default", "routing_disabled", "heuristic", "classifier", "fallback"}
        effective_route = (
            intent_decision.intent
            if intent_decision is not None
            and route_stage in _router_stages
            and intent_decision.intent != "general"
            else route_stage
        )

        # Deterministic messaging flow: preserve Roman Punjabi / Hinglish / Hindi verbatim,
        # resolve recipient, pause on Tier 2 HITL confirmation, never fake delivery.
        if intent_decision is not None and intent_decision.intent == "message":
            async for ev in self._stream_whatsapp_message_flow(
                intent=intent_decision,
                task_run_id=task_run_id,
                session_id=session_id,
                model_name=model_name,
                all_tools=all_tools,
                unattended=unattended,
                owner_id=owner_id,
            ):
                yield ev
            return

        # Deterministic verified news flow: always invoke search_news directly so small
        # local models never fabricate headlines, dates, or URLs (10x faster too!).
        if intent_decision is not None and intent_decision.is_news:
            async for ev in self._stream_news_flow(
                intent=intent_decision,
                raw_prompt=prompt,
                task_run_id=task_run_id,
                session_id=session_id,
                model_name=model_name,
                all_tools=all_tools,
                unattended=unattended,
                owner_id=owner_id,
                trace=trace,
                t_start=t_start,
            ):
                yield ev
            return

        # If user explicitly asked for web search and web_search is unavailable, be honest.
        if (
            intent_decision is not None
            and intent_decision.intent == "web_search"
            and not web_search_ready
            and all_tools
        ):
            msg = (
                "Web search is currently unavailable or disabled in LiteAgent "
                "(`web_search` MCP server is not enabled or unreachable). "
                "I did not perform a web search and will not search local knowledge "
                "instead. Enable **web_search** in the MCP panel and try again."
            )
            await self.db.add_message(
                session_id=session_id,
                role="assistant",
                content=msg,
                token_count=estimate_tokens(msg),
            )
            await self.db.update_task_run(
                task_run_id,
                status="completed",
                step_count=0,
                state_json=json.dumps({"intent": "web_search", "web_search_available": False}),
                completed=True,
            )
            if not unattended:
                await self._notify_completion(
                    owner_id=owner_id,
                    session_id=session_id,
                    task_run_id=task_run_id,
                    status="completed",
                    preview=msg,
                    route="web_search",
                )
            self._active_tokens.pop(task_run_id, None)
            yield ServerSentEvent(
                event="status",
                data=SSEStatusEvent(
                    task_run_id=task_run_id,
                    session_id=session_id,
                    stage="planning",
                    step=0,
                    model=model_name,
                    route="web_search",
                ).model_dump(),
            )
            yield ServerSentEvent(
                event="token",
                data=SSETokenEvent(delta=msg).model_dump(),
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

        routing_block = ""
        if intent_decision is not None and intent_decision.routing_note:
            routing_block = f"\n{intent_decision.routing_note}\n"
            if intent_decision.intent == "both" and not web_search_ready:
                routing_block += (
                    "IMPORTANT: `search_web` is currently UNAVAILABLE/disabled. "
                    "Explicitly tell the user that web search could not be performed, "
                    "and only report results from local tools that actually ran.\n"
                )
            if intent_decision.intent in {"rag_search", "both"} and not rag_ready:
                routing_block += (
                    "IMPORTANT: `search_knowledge_base` is currently UNAVAILABLE/disabled. "
                    "Explicitly tell the user if local knowledge search could not run.\n"
                )

        sys_text = (system_prompt or AUTONOMOUS_SYSTEM_INSTRUCTIONS) + mem_block + routing_block
        # For standalone web/RAG/device queries, do NOT inject unrelated prior turns
        # (prevents small local models from re-answering earlier messages and speeds TTFT).
        skip_unrelated_history = (
            intent_decision is not None
            and intent_decision.intent in {"web_search", "rag_search", "device_action"}
            and is_standalone_query(prompt)
        )
        prior_history = (
            []
            if skip_unrelated_history
            else prune_history_to_budget(
                history_rows[:-1] if history_rows else [],
                context_window=self.settings.context_window,
                prune_ratio=self.settings.context_prune_ratio,
            )
        )

        # Feed typo-normalized prompt when meaningful typos were corrected, while keeping DB raw.
        effective_prompt = (
            intent_decision.normalized_prompt
            if intent_decision is not None and intent_decision.normalized_prompt
            else prompt
        )
        user_input: str | list[Any]
        if image_attachments:
            user_input = [
                prompt,
                *[BinaryContent(data=data, media_type=mime) for data, mime in image_attachments],
            ]
        else:
            user_input = effective_prompt

        # Fast path: skip attaching 40+ MCP tool schemas on trivial greetings/acks.
        skip_tools = not image_attachments and is_trivial_greeting(prompt)
        allowed_tools = intent_decision.allowed_tools if intent_decision is not None else None
        # Only restrict to allowed_tools when the MCP server actually has matching tools.
        if allowed_tools is not None and not any(
            t.name in allowed_tools and t.available and t.enabled for t in all_tools
        ):
            allowed_tools = None
        toolsets: list[AbstractToolset[RuntimeDeps]] = []
        if not skip_tools and all_tools:
            toolsets.append(_MCPPolicyToolset(self.mcp_client, allowed_tools=allowed_tools))
        if (
            not skip_tools
            and self.tool_registry is not None
            and self.tool_service is not None
            and self.tool_registry.enabled_tools()
        ):
            toolsets.append(_RegistryPolicyToolset(self.tool_registry, allowed_tools=allowed_tools))
        ep_url, ep_key, _ep_type, ep_label, actual_model = await self._resolve_model_endpoint(
            model_name
        )
        trace.provider = ep_label
        agent: Agent[RuntimeDeps, str] = Agent(
            model=self._build_model(actual_model, base_url=ep_url, api_key=ep_key),
            deps_type=RuntimeDeps,
            instructions=sys_text,
            retries=2,
            toolsets=toolsets,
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
            owner_id=owner_id,
            tool_service=self.tool_service,
        )

        run_error: tuple[str, str] | None = None
        cancelled = False

        model_settings: dict[str, Any] = {"temperature": temperature}
        if self.settings.disable_thinking and "qwen3" in model_name.lower():
            model_settings["extra_body"] = {"think": False}
            model_settings["openai_reasoning_effort"] = "none"

        async def _run_agent_stream() -> None:
            nonlocal cancelled, first_token_ms
            async with agent.run_stream_events(
                user_input,
                message_history=prior_history,
                deps=deps,
                usage_limits=UsageLimits(request_limit=max_steps),
                cancellation_token=cancel_token,
                timeout=self.settings.task_timeout_seconds,
                model_settings=model_settings,
            ) as events:
                async for ev in events:
                    if await is_disconnected():
                        cancel_token.cancel()
                        cancelled = True
                        break
                    delta = ""
                    if isinstance(ev, PartStartEvent) and isinstance(ev.part, TextPart):
                        delta = ev.part.content
                    elif isinstance(ev, PartDeltaEvent) and isinstance(ev.delta, TextPartDelta):
                        delta = ev.delta.content_delta
                    if delta:
                        if first_token_ms is None:
                            first_token_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
                            trace.ttft_ms = first_token_ms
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
                            route=effective_route,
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
                if not unattended:
                    await asyncio.shield(
                        self._notify_completion(
                            owner_id=owner_id,
                            session_id=session_id,
                            task_run_id=task_run_id,
                            status="cancelled",
                            preview="".join(chunks)[:160],
                            route=effective_route,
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
            st = "timeout" if run_error[0] == "task_timeout" else "error"
            trace.output_tokens = estimate_tokens(full_text)
            trace.llm_calls = max(1, step_counter[0] + 1)
            get_telemetry_store().record(trace.finalize(t_start=t_start, status=st))
            await self.db.update_task_run(
                task_run_id,
                status="failed",
                step_count=step_counter[0],
                state_json=json.dumps({"code": run_error[0], "error": run_error[1]}),
                completed=True,
            )
            if not unattended:
                await self._notify_completion(
                    owner_id=owner_id,
                    session_id=session_id,
                    task_run_id=task_run_id,
                    status="failed",
                    preview=full_text[:160] or run_error[1],
                    route=effective_route,
                    tools_used=step_counter[0] > 0,
                    error=run_error[1],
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
        total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        trace.exec_mode = "agent"
        trace.output_tokens = estimate_tokens(full_text)
        trace.llm_calls = max(1, step_counter[0] + 1)
        get_telemetry_store().record(
            trace.finalize(t_start=t_start, status="cancelled" if cancelled else "ok")
        )
        await self.db.update_task_run(
            task_run_id,
            status=final_status,
            step_count=step_counter[0],
            completed=True,
        )
        await self.db.record_run_metric(
            task_run_id=task_run_id,
            model=model_name,
            route_stage=effective_route,
            ttft_ms=first_token_ms,
            total_ms=total_ms,
            step_count=step_counter[0],
            first_attempt_valid=True,
        )
        if not unattended:
            await self._notify_completion(
                owner_id=owner_id,
                session_id=session_id,
                task_run_id=task_run_id,
                status=final_status,
                preview=full_text,
                route=effective_route,
                tools_used=step_counter[0] > 0,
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

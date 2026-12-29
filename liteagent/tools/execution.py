"""Central tool execution service with validation, 3-tier HITL, audit, and idempotency."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from fastapi.sse import ServerSentEvent

from liteagent.agent.approvals import ApprovalManager
from liteagent.config import Settings
from liteagent.db import Database
from liteagent.memory.store import MemoryStore
from liteagent.rag.store import RAGStore
from liteagent.schemas import (
    SSEApprovalRequiredEvent,
    SSEToolResultEvent,
    SSEToolStartEvent,
)
from liteagent.tools.registry import ToolContext, ToolDefinition, ToolRegistry

EmitEvent = Callable[[ServerSentEvent], Awaitable[None]]


async def _noop_emit(_event: ServerSentEvent) -> None:
    return None


@dataclass(slots=True)
class ToolExecutionResult:
    """Model-independent result of a validated, policy-checked tool call."""

    execution_id: str
    tool_name: str
    ok: bool
    status: str
    output: str
    risk_tier: int
    duration_ms: int
    duplicate: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "execution_id": self.execution_id,
            "tool_name": self.tool_name,
            "ok": self.ok,
            "status": self.status,
            "output": self.output,
            "risk_tier": self.risk_tier,
            "duration_ms": self.duration_ms,
            "duplicate": self.duplicate,
        }


class ToolExecutionService:
    """Single gate through which every model/tool invocation is validated and audited."""

    def __init__(
        self,
        *,
        registry: ToolRegistry,
        db: Database,
        settings: Settings,
        approval_manager: ApprovalManager | None = None,
        memory_store: MemoryStore | None = None,
        rag_store: RAGStore | None = None,
    ) -> None:
        self.registry = registry
        self.db = db
        self.settings = settings
        self.approval_manager = approval_manager
        self.memory_store = memory_store
        self.rag_store = rag_store

    def _requires_approval(self, risk_tier: int, unattended: bool) -> bool:
        if unattended and risk_tier >= 1:
            return True
        if risk_tier >= 2:
            return True
        return risk_tier == 1 and self.settings.tier1_require_approval

    async def execute(
        self,
        tool_name: str,
        raw_args: dict[str, Any],
        *,
        owner_id: str = "local-owner",
        session_id: str | None = None,
        task_run_id: str | None = None,
        step: int = 1,
        emit_event: EmitEvent | None = None,
        idempotency_key: str | None = None,
        device_id: str = "server",
        unattended: bool = False,
    ) -> ToolExecutionResult:
        """Validate args, apply HITL policy, execute handler, and persist the result."""
        emit = emit_event or _noop_emit
        definition: ToolDefinition | None = self.registry.get(tool_name)
        if definition is None:
            return ToolExecutionResult(
                execution_id="",
                tool_name=tool_name,
                ok=False,
                status="denied",
                output=f"Tool '{tool_name}' is not registered.",
                risk_tier=2,
                duration_ms=0,
            )

        if not definition.enabled:
            return await self._reject_early(
                definition,
                owner_id,
                session_id,
                task_run_id,
                raw_args,
                "Tool is currently disabled.",
                status="denied",
                device_id=device_id,
                idempotency_key=idempotency_key,
            )
        if not definition.available:
            return await self._reject_early(
                definition,
                owner_id,
                session_id,
                task_run_id,
                raw_args,
                "Tool is currently unavailable.",
                status="denied",
                device_id=device_id,
                idempotency_key=idempotency_key,
            )

        # Strict JSON-schema/Pydantic validation happens before any side effects.
        try:
            validated = definition.validate_args(raw_args)
        except ValueError as exc:
            return await self._reject_early(
                definition,
                owner_id,
                session_id,
                task_run_id,
                raw_args,
                str(exc),
                status="failed",
                device_id=device_id,
                idempotency_key=idempotency_key,
            )
        args_dict = validated.model_dump()

        # Idempotency: repeated retries from offline clients return prior persisted result.
        if idempotency_key:
            prior = await self.db.get_tool_execution_by_idempotency(
                owner_id, tool_name, idempotency_key
            )
            if prior is not None and prior["status"] in {"completed", "failed", "denied"}:
                output = str(prior.get("result_json") or prior.get("error") or "")
                return ToolExecutionResult(
                    execution_id=str(prior["id"]),
                    tool_name=tool_name,
                    ok=prior["status"] == "completed",
                    status=str(prior["status"]),
                    output=output,
                    risk_tier=int(prior["risk_tier"]),
                    duration_ms=0,
                    duplicate=True,
                )

        record = await self.db.create_tool_execution(
            owner_id=owner_id,
            tool_name=tool_name,
            risk_tier=definition.risk_tier,
            args_json=json.dumps(args_dict, ensure_ascii=False),
            status="requested",
            session_id=session_id,
            task_run_id=task_run_id,
            idempotency_key=idempotency_key,
            device_id=device_id,
        )
        execution_id = str(record["id"])

        await emit(
            ServerSentEvent(
                event="tool_start",
                data=SSEToolStartEvent(
                    tool_name=tool_name,
                    risk_tier=definition.risk_tier,
                    args=args_dict,
                ).model_dump(),
            )
        )

        exec_args = args_dict
        audit_id: str | None = None
        if self._requires_approval(definition.risk_tier, unattended):
            if self.approval_manager is None or session_id is None or task_run_id is None:
                msg = (
                    f"Tool '{tool_name}' requires HITL approval (tier {definition.risk_tier}), "
                    "but no approval context/session was supplied."
                )
                await self.db.update_tool_execution(
                    execution_id, status="denied", result_json=json.dumps({"error": msg})
                )
                return ToolExecutionResult(
                    execution_id=execution_id,
                    tool_name=tool_name,
                    ok=False,
                    status="denied",
                    output=msg,
                    risk_tier=definition.risk_tier,
                    duration_ms=0,
                )

            await self.db.update_tool_execution(execution_id, status="pending_approval")
            if task_run_id:
                try:
                    await self.db.update_task_run(
                        task_run_id, status="waiting_approval", step_count=step
                    )
                except Exception:
                    pass

            async def _on_created(payload: dict[str, Any]) -> None:
                await emit(
                    ServerSentEvent(
                        event="approval_required",
                        data=SSEApprovalRequiredEvent(**payload).model_dump(),
                    )
                )

            def _validate_modified(candidate: dict[str, Any]) -> dict[str, Any]:
                return definition.validate_args(candidate).model_dump()

            outcome = await self.approval_manager.request_approval(
                task_run_id=task_run_id,
                session_id=session_id,
                tool_name=tool_name,
                risk_tier=definition.risk_tier,
                args=args_dict,
                timeout_seconds=self.settings.approval_timeout_seconds,
                validator=_validate_modified,
                on_created=_on_created,
            )
            audit_id = outcome.approval_id
            if not outcome.approved:
                msg = f"Tool '{tool_name}' was {outcome.status} and did not execute."
                await self.db.update_tool_execution(
                    execution_id, status="denied", result_json=json.dumps({"error": msg})
                )
                await emit(
                    ServerSentEvent(
                        event="tool_result",
                        data=SSEToolResultEvent(
                            tool_name=tool_name,
                            ok=False,
                            output_preview=msg[:300],
                            duration_ms=0,
                        ).model_dump(),
                    )
                )
                if task_run_id:
                    try:
                        await self.db.update_task_run(
                            task_run_id, status="running", step_count=step
                        )
                    except Exception:
                        pass
                return ToolExecutionResult(
                    execution_id=execution_id,
                    tool_name=tool_name,
                    ok=False,
                    status="denied",
                    output=msg,
                    risk_tier=definition.risk_tier,
                    duration_ms=0,
                )
            exec_args = outcome.args
            if task_run_id:
                try:
                    await self.db.update_task_run(task_run_id, status="running", step_count=step)
                except Exception:
                    pass

        await self.db.update_tool_execution(execution_id, status="running")
        t0 = time.monotonic()
        try:
            result = await definition.handler(
                ToolContext(
                    db=self.db,
                    owner_id=owner_id,
                    session_id=session_id,
                    task_run_id=task_run_id,
                    memory_store=self.memory_store,
                    rag_store=self.rag_store,
                    device_id=device_id,
                ),
                validated.model_copy(update=exec_args)
                if hasattr(validated, "model_copy")
                else validated,
            )
            output = (
                result
                if isinstance(result, str)
                else json.dumps(result, ensure_ascii=False, default=str)
            )
            status = "completed"
            ok = True
            error = None
        except Exception as exc:  # noqa: BLE001 - handler failure becomes tool error
            output = f"Tool '{tool_name}' failed: {exc}"
            status = "failed"
            ok = False
            error = str(exc)

        duration_ms = int((time.monotonic() - t0) * 1000)
        cap = self.settings.max_tool_output_chars
        bounded = output[:cap] + "\n...[truncated]" if len(output) > cap else output
        await self.db.update_tool_execution(
            execution_id,
            status=status,
            result_json=json.dumps({"output": bounded, "ok": ok}, ensure_ascii=False),
            error=error,
        )
        if audit_id:
            await self._update_audit(
                audit_id,
                approval_status="modified" if exec_args != args_dict else "approved",
                output_preview=bounded,
                duration_ms=duration_ms,
            )
        else:
            await self._log_audit(
                task_run_id=task_run_id,
                definition=definition,
                args=exec_args,
                approval_status="auto",
                output=bounded,
                duration_ms=duration_ms,
            )
        await emit(
            ServerSentEvent(
                event="tool_result",
                data=SSEToolResultEvent(
                    tool_name=tool_name,
                    ok=ok,
                    output_preview=bounded[:300],
                    duration_ms=duration_ms,
                ).model_dump(),
            )
        )
        return ToolExecutionResult(
            execution_id=execution_id,
            tool_name=tool_name,
            ok=ok,
            status=status,
            output=bounded,
            risk_tier=definition.risk_tier,
            duration_ms=duration_ms,
        )

    async def _reject_early(
        self,
        definition: ToolDefinition,
        owner_id: str,
        session_id: str | None,
        task_run_id: str | None,
        raw_args: dict[str, Any],
        msg: str,
        *,
        status: str,
        device_id: str,
        idempotency_key: str | None,
    ) -> ToolExecutionResult:
        record = await self.db.create_tool_execution(
            owner_id=owner_id,
            tool_name=definition.name,
            risk_tier=definition.risk_tier,
            args_json=json.dumps(raw_args, ensure_ascii=False, default=str),
            status=status,
            session_id=session_id,
            task_run_id=task_run_id,
            idempotency_key=idempotency_key,
            device_id=device_id,
        )
        await self.db.update_tool_execution(
            str(record["id"]),
            status=status,
            result_json=json.dumps({"error": msg}, ensure_ascii=False),
            error=msg,
        )
        await self._log_audit(
            task_run_id=task_run_id,
            definition=definition,
            args=raw_args,
            approval_status="rejected" if status == "denied" else "auto",
            output=msg,
            duration_ms=0,
        )
        return ToolExecutionResult(
            execution_id=str(record["id"]),
            tool_name=definition.name,
            ok=False,
            status=status,
            output=msg,
            risk_tier=definition.risk_tier,
            duration_ms=0,
        )

    async def _log_audit(
        self,
        *,
        task_run_id: str | None,
        definition: ToolDefinition,
        args: dict[str, Any],
        approval_status: str,
        output: str,
        duration_ms: int,
    ) -> None:
        if not task_run_id:
            return
        valid_status = approval_status
        if valid_status not in {"auto", "pending", "approved", "modified", "rejected", "timeout"}:
            valid_status = "rejected"
        try:
            await self.db.log_tool_audit(
                task_run_id=task_run_id,
                tool_name=definition.name,
                risk_tier=definition.risk_tier,
                args_json=json.dumps(args, ensure_ascii=False, default=str),
                approval_status=valid_status,
                output_preview=output,
                duration_ms=duration_ms,
            )
        except Exception:
            # Audit failure must not crash tool execution; execution row is still persisted.
            pass

    async def _update_audit(
        self,
        audit_id: str,
        *,
        approval_status: str,
        output_preview: str,
        duration_ms: int,
    ) -> None:
        try:
            await self.db.update_tool_audit(
                audit_id,
                approval_status=approval_status,
                output_preview=output_preview,
                duration_ms=duration_ms,
            )
        except Exception:
            pass

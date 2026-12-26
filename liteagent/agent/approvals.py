"""In-memory HITL ApprovalManager using asyncio.Event and SQLite tool_audit_log."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

from liteagent.db import Database


@dataclass(slots=True)
class ApprovalOutcome:
    """Result of waiting on a HITL approval gate."""

    approval_id: str
    status: Literal["approved", "modified", "rejected", "timeout"]
    approved: bool
    args: dict[str, Any]


@dataclass(slots=True)
class _PendingEntry:
    approval_id: str
    tool_name: str
    risk_tier: int
    original_args: dict[str, Any]
    validator: Callable[[dict[str, Any]], dict[str, Any]] | None
    event: asyncio.Event = field(default_factory=asyncio.Event)
    status: Literal["approved", "modified", "rejected", "timeout"] = "rejected"
    approved: bool = False
    final_args: dict[str, Any] = field(default_factory=dict)


class ApprovalManager:
    """Pauses Tier 1/2 tool execution until approved, modified, rejected, or timed out."""

    def __init__(self, db: Database, default_timeout_seconds: float = 300.0) -> None:
        self.db = db
        self.default_timeout_seconds = default_timeout_seconds
        self._pending: dict[str, _PendingEntry] = {}

    async def request_approval(
        self,
        *,
        task_run_id: str,
        session_id: str = "",
        tool_name: str,
        risk_tier: int,
        args: dict[str, Any],
        timeout_seconds: float | None = None,
        validator: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        on_created: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        extra_meta: dict[str, Any] | None = None,
    ) -> ApprovalOutcome:
        """Log pending request to tool_audit_log & approvals, emit event, and wait."""
        approval_id = str(uuid4())
        timeout = timeout_seconds or self.default_timeout_seconds
        expires_at = (datetime.now(UTC) + timedelta(seconds=timeout)).isoformat()
        args_json = json.dumps(args, ensure_ascii=False)

        await self.db.log_tool_audit(
            audit_id=approval_id,
            task_run_id=task_run_id,
            tool_name=tool_name,
            risk_tier=risk_tier,
            args_json=args_json,
            approval_status="pending",
        )
        if session_id:
            await self.db.create_approval(
                approval_id=approval_id,
                task_run_id=task_run_id,
                session_id=session_id,
                tool_name=tool_name,
                risk_tier=risk_tier,
                args_json=args_json,
                expires_at=expires_at,
            )

        entry = _PendingEntry(
            approval_id=approval_id,
            tool_name=tool_name,
            risk_tier=risk_tier,
            original_args=args,
            validator=validator,
            final_args=args,
        )
        self._pending[approval_id] = entry

        if on_created is not None:
            await on_created(
                {
                    "approval_id": approval_id,
                    "tool_name": tool_name,
                    "risk_tier": risk_tier,
                    "args": args,
                    "expires_at": expires_at,
                    **(extra_meta or {}),
                }
            )

        try:
            await asyncio.wait_for(entry.event.wait(), timeout=timeout)
            return ApprovalOutcome(
                approval_id=approval_id,
                status=entry.status,
                approved=entry.approved,
                args=entry.final_args,
            )
        except TimeoutError:
            await self.db.update_approval_status(approval_id, "timeout")
            await self.db.update_tool_audit(
                approval_id,
                approval_status="timeout",
                output_preview=f"Approval '{approval_id}' timed out after {timeout}s.",
            )
            return ApprovalOutcome(
                approval_id=approval_id,
                status="timeout",
                approved=False,
                args=args,
            )
        except asyncio.CancelledError:
            await self.db.update_tool_audit(
                approval_id,
                approval_status="rejected",
                output_preview="Task cancelled while awaiting HITL approval.",
            )
            raise
        finally:
            self._pending.pop(approval_id, None)

    async def resolve(
        self,
        approval_id: str,
        decision: Literal["approve", "reject", "modify"],
        modified_args: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Resolve a pending approval, re-validate modified args, and wake the waiting tool."""
        entry = self._pending.get(approval_id)
        if entry is None:
            return None

        if decision == "approve":
            entry.status = "approved"
            entry.approved = True
            entry.final_args = entry.original_args
        elif decision == "modify":
            if modified_args is None:
                raise ValueError("modified_args is required when decision is 'modify'.")
            validated = (
                entry.validator(modified_args)
                if entry.validator is not None
                else dict(modified_args)
            )
            entry.status = "modified"
            entry.approved = True
            entry.final_args = validated
        else:
            entry.status = "rejected"
            entry.approved = False
            entry.final_args = entry.original_args

        await self.db.update_approval_status(approval_id, entry.status)
        await self.db.update_tool_audit(
            approval_id,
            approval_status=entry.status,
            args_json=json.dumps(entry.final_args, ensure_ascii=False),
        )
        entry.event.set()
        return {
            "approval_id": approval_id,
            "status": entry.status,
            "tool_name": entry.tool_name,
        }

    def list_pending(self) -> list[dict[str, Any]]:
        """Return metadata for all currently paused tool approvals."""
        return [
            {
                "approval_id": e.approval_id,
                "tool_name": e.tool_name,
                "risk_tier": e.risk_tier,
                "args": e.original_args,
            }
            for e in self._pending.values()
        ]

    async def reject_all_pending(self) -> int:
        """Immediately reject every in-flight approval (used by Emergency Stop)."""
        ids = list(self._pending.keys())
        count = 0
        for aid in ids:
            res = await self.resolve(aid, "reject")
            if res is not None:
                count += 1
        return count

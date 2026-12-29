"""In-memory HITL ApprovalManager using asyncio.Event and SQLite audit/approvals."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

from liteagent.db import Database


class ApprovalReplayError(ValueError):
    """Raised when an approval decision nonce is replayed."""


class ApprovalExpiredError(ValueError):
    """Raised when a decision targets an approval already past expiry."""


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
    owner_id: str = "local-owner"
    session_id: str = ""
    task_run_id: str = ""
    expires_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    expires_at_iso: str = ""
    created_at: str = ""
    extra_meta: dict[str, Any] = field(default_factory=dict)
    event: asyncio.Event = field(default_factory=asyncio.Event)
    status: Literal["approved", "modified", "rejected", "timeout"] = "rejected"
    approved: bool = False
    final_args: dict[str, Any] = field(default_factory=dict)
    resolved: bool = False
    resolving: bool = False


class ApprovalManager:
    """Pauses Tier 1/2 tool execution until approved, modified, rejected, or timed out."""

    def __init__(
        self,
        db: Database,
        default_timeout_seconds: float = 300.0,
        notifications: Any | None = None,
    ) -> None:
        self.db = db
        self.default_timeout_seconds = default_timeout_seconds
        self.notifications = notifications
        self._pending: dict[str, _PendingEntry] = {}

    async def _notify(self, coro: Awaitable[Any] | None) -> None:
        if coro is None:
            return
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception:
            # Notification delivery failures must never break HITL/task execution.
            pass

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
        owner_id: str = "local-owner",
    ) -> ApprovalOutcome:
        """Log pending request, emit event + notifications, and wait for decision."""
        approval_id = str(uuid4())
        timeout = timeout_seconds or self.default_timeout_seconds
        expires_dt = datetime.now(UTC) + timedelta(seconds=timeout)
        expires_at = expires_dt.isoformat()
        created_at = datetime.now(UTC).isoformat()
        args_json = json.dumps(args, ensure_ascii=False)
        meta = dict(extra_meta or {})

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
                owner_id=owner_id,
            )

        entry = _PendingEntry(
            approval_id=approval_id,
            tool_name=tool_name,
            risk_tier=risk_tier,
            original_args=args,
            validator=validator,
            owner_id=owner_id,
            session_id=session_id,
            task_run_id=task_run_id,
            expires_at=expires_dt,
            expires_at_iso=expires_at,
            created_at=created_at,
            extra_meta=meta,
            final_args=args,
        )
        self._pending[approval_id] = entry

        if self.notifications is not None:
            await self._notify(
                self.notifications.notify_approval_created(
                    owner_id=owner_id,
                    approval_id=approval_id,
                    task_run_id=task_run_id,
                    session_id=session_id,
                    tool_name=tool_name,
                    risk_tier=risk_tier,
                    expires_at=expires_at,
                    description=str(meta.get("description", "")),
                    category=str(meta.get("category", "")),
                    server_name=str(meta.get("server_name", "")),
                    target_resource=str(meta.get("target_resource", "")),
                    consequences=str(meta.get("consequences", "")),
                    args=args,
                    timeout_seconds=timeout,
                )
            )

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
            entry.resolved = True
            entry.status = "timeout"
            entry.approved = False
            await self.db.update_approval_status(approval_id, "timeout")
            await self.db.update_tool_audit(
                approval_id,
                approval_status="timeout",
                output_preview=f"Approval '{approval_id}' timed out after {timeout}s.",
            )
            if self.notifications is not None:
                await self._notify(
                    self.notifications.notify_approval_rejected(
                        owner_id=owner_id,
                        approval_id=approval_id,
                        tool_name=tool_name,
                        task_run_id=task_run_id,
                        session_id=session_id,
                        status="timeout",
                    )
                )
            return ApprovalOutcome(
                approval_id=approval_id,
                status="timeout",
                approved=False,
                args=args,
            )
        except asyncio.CancelledError:
            entry.resolved = True
            entry.status = "rejected"
            entry.approved = False
            try:
                await asyncio.shield(
                    self.db.update_approval_status(approval_id, "rejected")
                )
                await asyncio.shield(
                    self.db.update_tool_audit(
                        approval_id,
                        approval_status="rejected",
                        output_preview="Task cancelled while awaiting HITL approval.",
                    )
                )
            except Exception:
                pass
            if self.notifications is not None:
                await asyncio.shield(
                    self._notify(
                        self.notifications.notify_approval_rejected(
                            owner_id=owner_id,
                            approval_id=approval_id,
                            tool_name=tool_name,
                            task_run_id=task_run_id,
                            session_id=session_id,
                            status="cancelled",
                        )
                    )
                )
            raise
        finally:
            self._pending.pop(approval_id, None)

    async def resolve(
        self,
        approval_id: str,
        decision: Literal["approve", "reject", "modify"],
        modified_args: dict[str, Any] | None = None,
        *,
        owner_id: str | None = None,
        decision_nonce: str | None = None,
    ) -> dict[str, Any] | None:
        """Resolve a pending approval with ownership, expiry, and replay protection."""
        entry = self._pending.get(approval_id)
        if entry is None:
            return None
        if entry.resolved or entry.resolving:
            raise ApprovalReplayError("Approval has already been resolved.")
        if owner_id is not None and entry.owner_id != owner_id:
            return None

        now = datetime.now(UTC)
        if now >= entry.expires_at:
            entry.resolving = True
            entry.resolved = True
            entry.status = "timeout"
            entry.approved = False
            await self.db.update_approval_status(approval_id, "timeout")
            await self.db.update_tool_audit(
                approval_id,
                approval_status="timeout",
                output_preview=f"Approval '{approval_id}' expired before decision.",
            )
            entry.event.set()
            if self.notifications is not None:
                await self._notify(
                    self.notifications.notify_approval_rejected(
                        owner_id=entry.owner_id,
                        approval_id=approval_id,
                        tool_name=entry.tool_name,
                        task_run_id=entry.task_run_id,
                        session_id=entry.session_id,
                        status="timeout",
                    )
                )
            raise ApprovalExpiredError("Approval request has expired.")

        new_status: Literal["approved", "modified", "rejected"]
        new_approved: bool
        final_args: dict[str, Any]
        if decision == "approve":
            new_status = "approved"
            new_approved = True
            final_args = entry.original_args
        elif decision == "modify":
            if modified_args is None:
                raise ValueError("modified_args is required when decision is 'modify'.")
            validated = (
                entry.validator(modified_args)
                if entry.validator is not None
                else dict(modified_args)
            )
            new_status = "modified"
            new_approved = True
            final_args = validated
        else:
            new_status = "rejected"
            new_approved = False
            final_args = entry.original_args

        entry.resolving = True
        nonce = (decision_nonce or "").strip() or None
        if nonce is not None:
            try:
                existing = await self.db.get_approval_decision_by_nonce(nonce)
                if existing is not None:
                    raise ApprovalReplayError(
                        "Approval decision nonce has already been used."
                    )
            except Exception:
                entry.resolving = False
                raise

        try:
            await self.db.record_approval_decision(
                approval_id=approval_id,
                owner_id=entry.owner_id,
                decision=new_status,
                nonce=nonce,
            )
        except sqlite3.IntegrityError as exc:
            entry.resolving = False
            raise ApprovalReplayError(
                "Approval decision replay detected (already resolved/nonce reused)."
            ) from exc
        except Exception:
            entry.resolving = False
            raise

        entry.status = new_status
        entry.approved = new_approved
        entry.final_args = final_args
        entry.resolved = True
        await self.db.update_approval_status(approval_id, entry.status)
        await self.db.update_tool_audit(
            approval_id,
            approval_status=entry.status,
            args_json=json.dumps(entry.final_args, ensure_ascii=False),
        )
        entry.event.set()
        if self.notifications is not None:
            if entry.approved:
                await self._notify(
                    self.notifications.notify_approval_approved(
                        owner_id=entry.owner_id,
                        approval_id=approval_id,
                        tool_name=entry.tool_name,
                        task_run_id=entry.task_run_id,
                        session_id=entry.session_id,
                        status=entry.status,
                    )
                )
            else:
                await self._notify(
                    self.notifications.notify_approval_rejected(
                        owner_id=entry.owner_id,
                        approval_id=approval_id,
                        tool_name=entry.tool_name,
                        task_run_id=entry.task_run_id,
                        session_id=entry.session_id,
                        status="rejected",
                    )
                )
        return {
            "approval_id": approval_id,
            "status": entry.status,
            "tool_name": entry.tool_name,
        }

    def list_pending(
        self,
        owner_id: str | None = None,
        session_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return metadata for currently paused tool approvals (optionally owner-scoped)."""
        items: list[dict[str, Any]] = []
        for e in self._pending.values():
            if owner_id is not None and e.owner_id != owner_id:
                continue
            if session_id is not None and e.session_id != session_id:
                continue
            items.append(
                {
                    "approval_id": e.approval_id,
                    "tool_name": e.tool_name,
                    "risk_tier": e.risk_tier,
                    "args": e.original_args,
                    "session_id": e.session_id,
                    "task_run_id": e.task_run_id,
                    "expires_at": e.expires_at_iso,
                    "owner_id": e.owner_id,
                    "created_at": e.created_at,
                }
            )
        return items

    async def reject_all_pending(
        self,
        owner_id: str | None = None,
        *,
        status: Literal["rejected", "timeout"] = "rejected",
    ) -> int:
        """Immediately reject every in-flight approval (used by Emergency Stop)."""
        ids = list(self._pending.keys())
        count = 0
        for aid in ids:
            entry = self._pending.get(aid)
            if entry is None:
                continue
            if owner_id is not None and entry.owner_id != owner_id:
                continue
            try:
                res = await self.resolve(aid, "reject", owner_id=owner_id)
            except (ApprovalExpiredError, ApprovalReplayError):
                res = None
            if res is not None:
                count += 1
        return count

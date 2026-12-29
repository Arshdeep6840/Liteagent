"""Unified persistent notification service: SSE hubs, optional push & retry delivery.

Delivery failures are isolated from AI/task execution: persistence and SSE fan-out
never raise into callers, and external channel delivery runs in background tasks.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from collections import defaultdict
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
from fastapi.sse import ServerSentEvent

from liteagent.agent.event_bus import SessionEventBus
from liteagent.db import Database

logger = logging.getLogger(__name__)

_NOTIFICATION_CATEGORIES: dict[str, str] = {
    "chat_completed": "chat",
    "chat_completion": "chat",
    "task_completed": "task",
    "job_completed": "task",
    "workflow_completed": "task",
    "output_ready": "task",
    "task_failed": "task",
    "task_cancelled": "task",
    "approval_required": "approval",
    "approval_expiring": "approval",
    "approval_approved": "approval",
    "approval_completed": "approval",
    "approval_rejected": "approval",
}

_PREF_BY_TYPE: dict[str, str] = {
    "chat_completed": "chat_completion",
    "chat_completion": "chat_completion",
    "approval_required": "task_approval",
    "approval_expiring": "task_approval",
    "approval_approved": "task_approval",
    "approval_completed": "task_approval",
    "approval_rejected": "task_approval",
    "task_completed": "task_completion",
    "job_completed": "task_completion",
    "workflow_completed": "task_completion",
    "output_ready": "task_completion",
    "task_failed": "task_failure",
    "task_cancelled": "task_failure",
}


def _parse_metadata(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, TypeError):
            pass
    return {}


def notification_to_public(row: dict[str, Any]) -> dict[str, Any]:
    """Convert a SQLite notifications row into the public API/SSE representation."""
    metadata = _parse_metadata(row.get("metadata_json"))
    actions = metadata.get("actions")
    return {
        "id": str(row["id"]),
        "user_id": str(row["user_id"]),
        "title": str(row.get("title") or ""),
        "message": str(row.get("message") or ""),
        "notification_type": str(row.get("notification_type") or ""),
        "category": str(row.get("category") or "system"),
        "related_chat_id": row.get("related_chat_id"),
        "related_task_id": row.get("related_task_id"),
        "status": str(row.get("status") or "delivered"),
        "is_read": bool(row.get("is_read")),
        "created_at": str(row.get("created_at") or ""),
        "read_at": row.get("read_at"),
        "metadata": metadata,
        "actions": list(actions) if isinstance(actions, list) else [],
    }


class NotificationService:
    """Persists per-user notifications, fans out live SSE events, and retries push."""

    def __init__(
        self,
        event_bus: SessionEventBus,
        ntfy_url: str | None = None,
        db: Database | None = None,
        *,
        max_user_queue_size: int = 256,
        max_delivery_attempts: int = 3,
        retry_interval_seconds: float = 2.0,
    ) -> None:
        self.event_bus = event_bus
        self.ntfy_url = ntfy_url.strip() if ntfy_url else None
        self.db = db
        self.max_delivery_attempts = max(1, int(max_delivery_attempts))
        self.retry_interval_seconds = max(0.05, float(retry_interval_seconds))
        self.sent_alerts: list[dict[str, Any]] = []
        self._max_user_queue_size = max(1, int(max_user_queue_size))
        self._user_subscribers: dict[str, set[asyncio.Queue[ServerSentEvent]]] = defaultdict(set)
        self._delivery_tasks: set[asyncio.Task[Any]] = set()
        self._reminder_tasks: set[asyncio.Task[Any]] = set()
        self._scheduled_reminders: set[tuple[str, str]] = set()
        self._retry_task: asyncio.Task[None] | None = None
        self._closed = False

    # ------------------------------------------------------------------ Hubs

    def user_subscriber_count(self, user_id: str) -> int:
        """Return active notification SSE subscribers for one user."""
        return len(self._user_subscribers.get(user_id, ()))

    def publish_to_user(self, user_id: str, event: ServerSentEvent) -> bool:
        """Fan out an SSE event to every device stream of one isolated user."""
        delivered = False
        for queue in list(self._user_subscribers.get(user_id, ())):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
                delivered = True
            except asyncio.QueueFull:
                pass
        return delivered

    async def subscribe_user(
        self,
        user_id: str,
        *,
        keepalive_seconds: float | None = 15.0,
    ) -> AsyncIterator[ServerSentEvent]:
        """Yield live events for one user's devices (with periodic keepalive)."""
        queue: asyncio.Queue[ServerSentEvent] = asyncio.Queue(
            maxsize=self._max_user_queue_size
        )
        self._user_subscribers[user_id].add(queue)
        try:
            while True:
                try:
                    if keepalive_seconds is not None:
                        yield await asyncio.wait_for(queue.get(), timeout=keepalive_seconds)
                    else:
                        yield await queue.get()
                except TimeoutError:
                    yield ServerSentEvent(comment="keepalive")
        finally:
            subs = self._user_subscribers.get(user_id)
            if subs is not None:
                subs.discard(queue)
                if not subs:
                    self._user_subscribers.pop(user_id, None)

    # -------------------------------------------------------- Lifecycle/workers

    async def start(self) -> None:
        """Start the background failed-delivery retry loop."""
        self._closed = False
        if self._retry_task is None or self._retry_task.done():
            self._retry_task = asyncio.create_task(self._retry_loop())

    async def _retry_loop(self) -> None:
        try:
            while not self._closed:
                await asyncio.sleep(self.retry_interval_seconds)
                try:
                    await self.retry_failed_deliveries()
                except Exception:  # pragma: no cover - defensive isolation
                    logger.exception("Notification retry sweep failed")
        except asyncio.CancelledError:
            return

    async def close(self) -> None:
        """Cancel retry loop, expiry reminders, and pending delivery tasks."""
        self._closed = True
        if self._retry_task is not None and not self._retry_task.done():
            self._retry_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._retry_task
        for task in list(self._reminder_tasks):
            task.cancel()
        for task in list(self._delivery_tasks):
            task.cancel()
        pending = [*self._reminder_tasks, *self._delivery_tasks]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._reminder_tasks.clear()
        self._delivery_tasks.clear()

    async def drain_deliveries(self) -> None:
        """Wait for currently scheduled background delivery/reminder tasks."""
        pending = [*self._delivery_tasks, *self._reminder_tasks]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def _track_delivery_task(self, task: asyncio.Task[Any]) -> None:
        self._delivery_tasks.add(task)
        task.add_done_callback(self._delivery_tasks.discard)

    # ------------------------------------------------------ Core persistence

    async def create_notification(
        self,
        *,
        user_id: str,
        notification_type: str,
        title: str,
        message: str = "",
        category: str | None = None,
        related_chat_id: str | None = None,
        related_task_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        dedup_key: str | None = None,
        force: bool = False,
        publish_session: bool = True,
        schedule_external: bool = True,
    ) -> dict[str, Any] | None:
        """Persist + broadcast one notification; deduplicated and preference-aware."""
        owner = (user_id or "").strip() or "local-owner"
        resolved_category = category or _NOTIFICATION_CATEGORIES.get(
            notification_type, "system"
        )
        meta = dict(metadata or {})
        meta.setdefault("actions", [])
        try:
            prefs = (
                await self.db.get_notification_preferences(owner)
                if self.db is not None
                else {"chat_completion": True, "task_approval": True,
                      "task_completion": True, "task_failure": True,
                      "browser_push": True, "desktop_push": True,
                      "mobile_push": True, "sound_enabled": True}
            )
            if not force:
                pref_key = _PREF_BY_TYPE.get(notification_type)
                if pref_key is not None and not bool(prefs.get(pref_key, True)):
                    return None

            if self.db is not None:
                row, created = await self.db.create_notification_if_absent(
                    notification_id=str(uuid4()),
                    user_id=owner,
                    title=title[:240],
                    message=message[:2000],
                    notification_type=notification_type,
                    category=resolved_category,
                    related_chat_id=related_chat_id,
                    related_task_id=related_task_id,
                    metadata_json=json.dumps(meta, ensure_ascii=False, default=str),
                    dedup_key=dedup_key,
                )
                if not created:
                    return notification_to_public(row)
                if self.db is not None:
                    await self.db.record_notification_delivery(
                        notification_id=str(row["id"]),
                        user_id=owner,
                        channel="in_app",
                        status="sent",
                        attempts=1,
                    )
                public = notification_to_public(row)
            else:
                # Lightweight in-memory fallback (no DB wired).
                if dedup_key and any(
                    n.get("dedup_key") == dedup_key and n.get("user_id") == owner
                    for n in self.sent_alerts
                ):
                    return None
                public = {
                    "id": str(uuid4()),
                    "user_id": owner,
                    "title": title[:240],
                    "message": message[:2000],
                    "notification_type": notification_type,
                    "category": resolved_category,
                    "related_chat_id": related_chat_id,
                    "related_task_id": related_task_id,
                    "status": "delivered",
                    "is_read": False,
                    "created_at": datetime.now(UTC).isoformat(),
                    "read_at": None,
                    "metadata": meta,
                    "actions": list(meta.get("actions") or []),
                }
                self.sent_alerts.append({**public, "dedup_key": dedup_key})

            self.publish_to_user(
                owner,
                ServerSentEvent(event="notification", data=public),
            )
            if publish_session and related_chat_id:
                self.event_bus.publish(
                    related_chat_id,
                    ServerSentEvent(
                        event="notification",
                        data={**public, "type": notification_type, "session_id": related_chat_id},
                    ),
                )
            if schedule_external and self.db is not None:
                task = asyncio.create_task(self._deliver_external(public, prefs))
                self._track_delivery_task(task)
            return public
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Notification creation failed (isolated)")
            return None

    # ------------------------------------------------------ External channels

    async def _send_ntfy(self, title: str, message: str) -> bool:
        if not self.ntfy_url:
            return False
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.post(
                    self.ntfy_url,
                    content=message.encode("utf-8"),
                    headers={"Title": title},
                )
                return 200 <= resp.status_code < 300
        except Exception:
            return False

    async def _deliver_external(
        self,
        public: dict[str, Any],
        prefs: dict[str, Any],
    ) -> None:
        """Best-effort external push delivery; failures are recorded for retry."""
        owner = str(public["user_id"])
        notification_id = str(public["id"])
        if self.ntfy_url:
            ok = await self._send_ntfy(str(public["title"]), str(public["message"]))
            await self._record_delivery(
                notification_id=notification_id,
                user_id=owner,
                channel="ntfy",
                status="sent" if ok else "failed",
                device_id=None,
                last_error=None if ok else "ntfy_endpoint_unreachable",
            )
        if self.db is None:
            return
        devices = await self.db.list_notification_devices(owner, enabled_only=True)
        for device in devices:
            platform = str(device.get("platform") or "")
            device_id = str(device["id"])
            if platform == "web":
                if not bool(prefs.get("browser_push", True)):
                    continue
                ok, error, skipped = await self._send_web_push(device, public)
                await self._record_delivery(
                    notification_id=notification_id,
                    user_id=owner,
                    channel="web_push",
                    device_id=device_id,
                    status="sent" if ok else ("skipped" if skipped else "failed"),
                    last_error=error,
                )
            elif platform in {"android", "ios"}:
                if not bool(prefs.get("mobile_push", True)):
                    continue
                ok, error, skipped = await self._send_mobile_push(device, public)
                await self._record_delivery(
                    notification_id=notification_id,
                    user_id=owner,
                    channel="mobile_push",
                    device_id=device_id,
                    status="sent" if ok else ("skipped" if skipped else "failed"),
                    last_error=error,
                )
            elif platform in {"windows", "linux", "macos"}:
                if not bool(prefs.get("desktop_push", True)):
                    continue
                # Native OS toast is rendered by the desktop client on SSE delivery;
                # offline devices catch up from persistent history on reconnect.
                online = self.user_subscriber_count(owner) > 0
                await self._record_delivery(
                    notification_id=notification_id,
                    user_id=owner,
                    channel="desktop",
                    device_id=device_id,
                    status="sent" if online else "skipped",
                    last_error=None if online else "device_offline_replay_on_reconnect",
                )

    async def _send_web_push(
        self,
        device: dict[str, Any],
        public: dict[str, Any],
    ) -> tuple[bool, str | None, bool]:
        endpoint = str(device.get("push_endpoint") or "")
        p256dh = str(device.get("push_p256dh") or "")
        auth = str(device.get("push_auth") or "")
        if not (endpoint and p256dh and auth):
            return False, "web_push_subscription_incomplete", True
        private_key = os.environ.get("LITEAGENT_VAPID_PRIVATE_KEY", "").strip()
        subject = os.environ.get("LITEAGENT_VAPID_SUBJECT", "mailto:local@liteagent").strip()
        try:
            from pywebpush import webpush  # type: ignore[import-not-found]
        except Exception:
            return False, "pywebpush_not_installed_or_vapid_missing", False
        if not private_key:
            return False, "vapid_private_key_not_configured", False
        try:
            await asyncio.to_thread(
                webpush,
                subscription_info={
                    "endpoint": endpoint,
                    "keys": {"p256dh": p256dh, "auth": auth},
                },
                data=json.dumps(
                    {
                        "title": public["title"],
                        "body": public["message"],
                        "data": {
                            "notification_id": public["id"],
                            "related_chat_id": public.get("related_chat_id"),
                            "related_task_id": public.get("related_task_id"),
                            "category": public.get("category"),
                            "actions": public.get("actions") or [],
                        },
                    }
                ),
                vapid_private_key=private_key,
                vapid_claims={"sub": subject},
                timeout=5,
            )
            return True, None, False
        except Exception as exc:
            return False, f"web_push_failed: {exc}", False

    async def _send_mobile_push(
        self,
        device: dict[str, Any],
        public: dict[str, Any],
    ) -> tuple[bool, str | None, bool]:
        token = str(device.get("push_token") or "")
        if not token:
            return False, "fcm_device_token_missing", True
        credentials_path = os.environ.get("LITEAGENT_FCM_SERVICE_ACCOUNT_JSON", "").strip()
        if not credentials_path:
            return False, "fcm_credentials_not_configured", False
        try:
            import google.auth.transport.requests  # type: ignore[import-untyped]
            from google.oauth2 import service_account  # type: ignore[import-untyped]
        except Exception:
            return False, "google_auth_not_installed", False
        try:
            creds = await asyncio.to_thread(
                service_account.Credentials.from_service_account_file,
                credentials_path,
                scopes=["https://www.googleapis.com/auth/firebase.messaging"],
            )
            auth_req = google.auth.transport.requests.Request()
            await asyncio.to_thread(creds.refresh, auth_req)
            project_id = creds.project_id
            url = (
                f"https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"
            )
            payload = {
                "message": {
                    "token": token,
                    "notification": {
                        "title": str(public["title"])[:240],
                        "body": str(public["message"])[:1000],
                    },
                    "data": {
                        "notification_id": str(public["id"]),
                        "related_chat_id": str(public.get("related_chat_id") or ""),
                        "related_task_id": str(public.get("related_task_id") or ""),
                        "category": str(public.get("category") or ""),
                    },
                }
            }
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(
                    url,
                    json=payload,
                    headers={"Authorization": f"Bearer {creds.token}"},
                )
                if 200 <= resp.status_code < 300:
                    return True, None, False
                return False, f"fcm_http_{resp.status_code}: {resp.text[:200]}", False
        except Exception as exc:
            return False, f"fcm_send_failed: {exc}", False

    async def _record_delivery(
        self,
        *,
        notification_id: str,
        user_id: str,
        channel: str,
        status: str,
        device_id: str | None = None,
        last_error: str | None = None,
    ) -> None:
        if self.db is None:
            return
        next_retry = (
            (datetime.now(UTC) + timedelta(seconds=self.retry_interval_seconds)).isoformat()
            if status == "failed"
            else None
        )
        try:
            await self.db.record_notification_delivery(
                notification_id=notification_id,
                user_id=user_id,
                channel=channel,
                device_id=device_id,
                status=status,
                attempts=1 if status != "skipped" else 0,
                last_error=last_error,
                next_retry_at=next_retry,
            )
        except Exception:
            logger.exception("Failed to record notification delivery")

    async def retry_failed_deliveries(
        self,
        *,
        user_id: str | None = None,
        limit: int = 50,
    ) -> dict[str, int]:
        """Retry failed external channel deliveries with bounded attempts."""
        result = {"processed": 0, "sent": 0, "failed": 0, "skipped": 0}
        if self.db is None:
            return result
        deliveries = await self.db.list_notification_deliveries(
            user_id=user_id,
            status="failed",
            limit=limit,
        )
        for delivery in deliveries:
            attempts = int(delivery.get("attempts") or 0)
            if attempts >= self.max_delivery_attempts:
                continue
            notification_row = await self.db.get_notification(
                str(delivery["notification_id"]),
                str(delivery["user_id"]),
            )
            if notification_row is None:
                continue
            public = notification_to_public(notification_row)
            channel = str(delivery["channel"])
            ok, error, skipped = False, None, False
            if channel == "ntfy":
                ok = await self._send_ntfy(
                    str(public["title"]), str(public["message"])
                )
                error = None if ok else "ntfy_endpoint_unreachable"
            elif channel in {"web_push", "mobile_push"} and delivery.get("device_id"):
                devices = await self.db.list_notification_devices(
                    str(delivery["user_id"])
                )
                device = next(
                    (d for d in devices if str(d["id"]) == str(delivery["device_id"])),
                    None,
                )
                if device is None:
                    skipped, error = True, "device_unregistered"
                elif channel == "web_push":
                    ok, error, skipped = await self._send_web_push(device, public)
                else:
                    ok, error, skipped = await self._send_mobile_push(device, public)
            else:
                skipped, error = True, "unsupported_delivery_channel"

            result["processed"] += 1
            new_attempts = attempts + (0 if skipped else 1)
            if ok:
                status = "sent"
                result["sent"] += 1
            elif skipped:
                status = "skipped"
                result["skipped"] += 1
            else:
                status = "failed"
                result["failed"] += 1
            backoff = self.retry_interval_seconds * (2 ** max(0, new_attempts - 1))
            next_retry = (
                (datetime.now(UTC) + timedelta(seconds=backoff)).isoformat()
                if status == "failed"
                else None
            )
            await self.db.update_notification_delivery(
                str(delivery["id"]),
                status=status,
                attempts=new_attempts,
                last_error=error,
                next_retry_at=next_retry,
            )
        return result

    # --------------------------------------------- Approval expiry reminders

    def schedule_approval_expiry_reminder(
        self,
        *,
        approval_id: str,
        owner_id: str,
        session_id: str,
        task_run_id: str,
        tool_name: str,
        expires_at: str,
        delay_seconds: float,
    ) -> None:
        """Schedule a non-blocking 'approval about to expire' notification."""
        if delay_seconds < 0:
            delay_seconds = 0.0
        reminder_key = (approval_id, owner_id)
        if approval_id and reminder_key in self._scheduled_reminders:
            return
        if approval_id:
            self._scheduled_reminders.add(reminder_key)

        async def _remind() -> None:
            try:
                await asyncio.sleep(delay_seconds)
                if self.db is not None:
                    row = await self.db.get_approval(approval_id)
                    if row is None or str(row.get("status")) != "pending":
                        return
                await self.notify_approval_expiring(
                    owner_id=owner_id,
                    approval_id=approval_id,
                    session_id=session_id,
                    task_run_id=task_run_id,
                    tool_name=tool_name,
                    expires_at=expires_at,
                )
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("Approval expiry reminder failed (isolated)")
            finally:
                if approval_id:
                    self._scheduled_reminders.discard(reminder_key)

        task = asyncio.create_task(_remind())
        self._reminder_tasks.add(task)
        task.add_done_callback(self._reminder_tasks.discard)

    async def notify_approval_expiring(
        self,
        *,
        owner_id: str,
        approval_id: str,
        session_id: str = "",
        task_run_id: str = "",
        tool_name: str = "",
        expires_at: str = "",
    ) -> dict[str, Any] | None:
        return await self.create_notification(
            user_id=owner_id,
            notification_type="approval_expiring",
            title=f"Approval about to expire: {tool_name or 'tool action'}",
            message=(
                f"Approval '{approval_id}' for '{tool_name}' expires at {expires_at}."
                if expires_at
                else f"Approval '{approval_id}' for '{tool_name}' is about to expire."
            ),
            category="approval",
            related_chat_id=session_id or None,
            related_task_id=task_run_id or None,
            metadata={
                "approval_id": approval_id,
                "tool_name": tool_name,
                "expires_at": expires_at,
                "actions": ["approve", "reject"],
            },
            dedup_key=f"approval_expiring:{approval_id}",
        )

    # --------------------------------------------- Lifecycle notification APIs

    async def notify_chat_completed(
        self,
        *,
        owner_id: str,
        session_id: str,
        task_run_id: str,
        preview: str = "",
        route: str = "default",
    ) -> dict[str, Any] | None:
        summary = " ".join((preview or "").split())[:180]
        return await self.create_notification(
            user_id=owner_id,
            notification_type="chat_completed",
            title="Response ready",
            message=summary or "Your AI response has finished.",
            category="chat",
            related_chat_id=session_id,
            related_task_id=task_run_id,
            metadata={"route": route, "actions": ["open_chat"]},
            dedup_key=f"chat_completed:{session_id}:{task_run_id}",
        )

    async def notify_task_completed(
        self,
        *,
        owner_id: str,
        session_id: str = "",
        task_run_id: str = "",
        title: str = "Task completed",
        summary: str = "",
        route: str = "agent",
        metadata: dict[str, Any] | None = None,
        dedup_key: str | None = None,
        publish_session: bool = True,
    ) -> dict[str, Any] | None:
        text = " ".join((summary or "").split())[:240]
        meta = {
            "route": route,
            "output_ready": True,
            "actions": ["open_task"],
            **(metadata or {}),
        }
        return await self.create_notification(
            user_id=owner_id,
            notification_type="task_completed",
            title=title,
            message=text or "Background task completed successfully.",
            category="task",
            related_chat_id=session_id or None,
            related_task_id=task_run_id or None,
            metadata=meta,
            dedup_key=dedup_key or (f"task_completed:{task_run_id}" if task_run_id else None),
            publish_session=publish_session,
        )

    async def notify_task_failed(
        self,
        *,
        owner_id: str,
        session_id: str = "",
        task_run_id: str = "",
        summary: str = "",
        error: str = "",
        dedup_key: str | None = None,
        publish_session: bool = True,
    ) -> dict[str, Any] | None:
        text = " ".join((summary or error or "").split())[:240]
        return await self.create_notification(
            user_id=owner_id,
            notification_type="task_failed",
            title="Task failed",
            message=text or "A task failed and needs attention.",
            category="task",
            related_chat_id=session_id or None,
            related_task_id=task_run_id or None,
            metadata={"error": error[:240], "actions": ["open_task"]},
            dedup_key=dedup_key or (f"task_failed:{task_run_id}" if task_run_id else None),
            publish_session=publish_session,
        )

    async def notify_task_cancelled(
        self,
        *,
        owner_id: str,
        session_id: str = "",
        task_run_id: str = "",
        summary: str = "Task was cancelled.",
        dedup_key: str | None = None,
        publish_session: bool = True,
    ) -> dict[str, Any] | None:
        return await self.create_notification(
            user_id=owner_id,
            notification_type="task_cancelled",
            title="Task cancelled",
            message=summary[:240],
            category="task",
            related_chat_id=session_id or None,
            related_task_id=task_run_id or None,
            metadata={"actions": ["open_chat"]},
            dedup_key=dedup_key or (f"task_cancelled:{task_run_id}" if task_run_id else None),
            publish_session=publish_session,
        )

    async def notify_approval_created(
        self,
        *,
        owner_id: str,
        approval_id: str,
        task_run_id: str,
        session_id: str,
        tool_name: str,
        risk_tier: int = 1,
        expires_at: str = "",
        description: str = "",
        category: str = "",
        server_name: str = "",
        target_resource: str = "",
        consequences: str = "",
        args: dict[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any] | None:
        created = await self.create_notification(
            user_id=owner_id,
            notification_type="approval_required",
            title=f"Approval required: {tool_name}",
            message=(
                f"{description or tool_name} is waiting for approval"
                + (f" ({target_resource})." if target_resource else ".")
            ),
            category="approval",
            related_chat_id=session_id or None,
            related_task_id=task_run_id or None,
            metadata={
                "approval_id": approval_id,
                "tool_name": tool_name,
                "risk_tier": risk_tier,
                "expires_at": expires_at,
                "description": description[:240],
                "category": category,
                "server_name": server_name,
                "target_resource": target_resource[:240],
                "consequences": consequences[:240],
                "args": args or {},
                "actions": ["approve", "reject"],
            },
            dedup_key=f"approval_required:{approval_id}",
        )
        if created is not None and timeout_seconds is not None and expires_at:
            try:
                expires_dt = datetime.fromisoformat(expires_at)
                now = datetime.now(UTC)
                remaining = max(0.0, (expires_dt - now).total_seconds())
                # For short demo/test timeouts remind at 50% remaining; long waits 60s before.
                lead = remaining * 0.5 if remaining <= 60.0 else 60.0
                delay = max(0.0, remaining - lead)
                self.schedule_approval_expiry_reminder(
                    approval_id=approval_id,
                    owner_id=owner_id,
                    session_id=session_id,
                    task_run_id=task_run_id,
                    tool_name=tool_name,
                    expires_at=expires_at,
                    delay_seconds=delay,
                )
            except Exception:
                logger.exception("Could not schedule approval expiry reminder")
        return created

    async def notify_approval_approved(
        self,
        *,
        owner_id: str,
        approval_id: str,
        tool_name: str,
        task_run_id: str = "",
        session_id: str = "",
        status: str = "approved",
    ) -> dict[str, Any] | None:
        return await self.create_notification(
            user_id=owner_id,
            notification_type="approval_approved",
            title=f"Approved task started: {tool_name}",
            message=f"Approval {approval_id} was {status}. The task is now running.",
            category="approval",
            related_chat_id=session_id or None,
            related_task_id=task_run_id or None,
            metadata={
                "approval_id": approval_id,
                "tool_name": tool_name,
                "status": status,
                "actions": ["open_task"],
            },
            dedup_key=f"approval_approved:{approval_id}",
        )

    async def notify_approval_completed(
        self,
        *,
        owner_id: str,
        approval_id: str,
        tool_name: str,
        task_run_id: str = "",
        session_id: str = "",
        ok: bool = True,
        preview: str = "",
    ) -> dict[str, Any] | None:
        return await self.create_notification(
            user_id=owner_id,
            notification_type="approval_completed" if ok else "task_failed",
            title=(
                f"Approved task completed: {tool_name}"
                if ok
                else f"Approved task failed: {tool_name}"
            ),
            message=(" ".join((preview or "").split())[:240] or f"'{tool_name}' finished."),
            category="approval" if ok else "task",
            related_chat_id=session_id or None,
            related_task_id=task_run_id or None,
            metadata={
                "approval_id": approval_id,
                "tool_name": tool_name,
                "ok": ok,
                "actions": ["open_task"],
            },
            dedup_key=f"approval_completed:{approval_id}",
        )

    async def notify_approval_rejected(
        self,
        *,
        owner_id: str,
        approval_id: str,
        tool_name: str,
        task_run_id: str = "",
        session_id: str = "",
        status: str = "rejected",
    ) -> dict[str, Any] | None:
        if status == "timeout":
            title = f"Approval expired: {tool_name}"
            message = (
                f"Approval for tool '{tool_name}' expired before a decision was made "
                "and did not execute."
            )
        elif status == "cancelled":
            title = f"Task cancelled: {tool_name}"
            message = (
                f"Tool '{tool_name}' was cancelled while waiting for approval "
                "and did not execute."
            )
        else:
            title = f"Task rejected: {tool_name}"
            message = f"Tool '{tool_name}' was {status} and did not execute."
        return await self.create_notification(
            user_id=owner_id,
            notification_type="approval_rejected",
            title=title,
            message=message,
            category="approval",
            related_chat_id=session_id or None,
            related_task_id=task_run_id or None,
            metadata={
                "approval_id": approval_id,
                "tool_name": tool_name,
                "status": status,
                "actions": ["open_chat"],
            },
            dedup_key=f"approval_rejected:{approval_id}",
        )

    # ------------------------------------------- Legacy scheduler entrypoints

    async def notify_approval_required(
        self,
        *,
        session_id: str,
        job_name: str,
        tool_name: str = "",
        owner_id: str = "local-owner",
        approval_id: str = "",
        task_run_id: str = "",
        job_id: str = "",
        expires_at: str = "",
        risk_tier: int = 1,
        args: dict[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        """Alert connected devices that an unattended job paused for HITL approval."""
        payload = {
            "type": "unattended_approval_required",
            "session_id": session_id,
            "job_name": job_name,
            "tool_name": tool_name,
        }
        self.sent_alerts.append(payload)
        self.event_bus.publish(
            session_id,
            ServerSentEvent(event="notification", data=payload),
        )
        if self.ntfy_url:
            task = asyncio.create_task(
                self._send_ntfy(
                    f"LiteAgent Approval Needed ({job_name})",
                    f"Unattended job '{job_name}' paused for approval.",
                )
            )
            self._track_delivery_task(task)
        await self.create_notification(
            user_id=owner_id,
            notification_type="approval_required",
            title=f"Approval required: {tool_name or job_name}",
            message=f"Unattended job '{job_name}' paused for approval of '{tool_name or 'tool'}'.",
            category="approval",
            related_chat_id=session_id or None,
            related_task_id=task_run_id or None,
            metadata={
                "approval_id": approval_id,
                "job_id": job_id,
                "job_name": job_name,
                "tool_name": tool_name,
                "risk_tier": risk_tier,
                "expires_at": expires_at,
                "args": args or {},
                "actions": ["approve", "reject"],
                "legacy_type": "unattended_approval_required",
            },
            dedup_key=(
                f"approval_required:{approval_id}"
                if approval_id
                else f"job_approval:{job_id}:{session_id}:{tool_name}"
            ),
            publish_session=False,
        )
        if approval_id and expires_at and timeout_seconds is not None:
            try:
                expires_dt = datetime.fromisoformat(expires_at)
                remaining = max(0.0, (expires_dt - datetime.now(UTC)).total_seconds())
                lead = remaining * 0.5 if remaining <= 60.0 else 60.0
                self.schedule_approval_expiry_reminder(
                    approval_id=approval_id,
                    owner_id=owner_id,
                    session_id=session_id,
                    task_run_id=task_run_id,
                    tool_name=tool_name,
                    expires_at=expires_at,
                    delay_seconds=max(0.0, remaining - lead),
                )
            except Exception:
                logger.exception("Could not schedule approval expiry reminder")

    async def notify_job_digest(
        self,
        *,
        session_id: str,
        job_name: str,
        status: str,
        summary: str = "",
        owner_id: str = "local-owner",
        job_id: str = "",
        task_run_id: str = "",
    ) -> None:
        """Broadcast a scheduled job completion digest to connected devices."""
        payload = {
            "type": "job_digest",
            "session_id": session_id,
            "job_name": job_name,
            "status": status,
            "summary": summary[:300],
        }
        self.sent_alerts.append(payload)
        self.event_bus.publish(
            session_id,
            ServerSentEvent(event="notification", data=payload),
        )
        if self.ntfy_url:
            task = asyncio.create_task(
                self._send_ntfy(
                    f"LiteAgent Job {status}: {job_name}",
                    summary[:300]
                    or f"Scheduled job '{job_name}' finished with status '{status}'.",
                )
            )
            self._track_delivery_task(task)
        digest_key = (
            f"job_digest:{job_id}:{task_run_id}"
            if job_id and task_run_id
            else (f"job_digest:{job_id}:{status}" if job_id else None)
        )
        normalized = status.lower()
        if normalized == "completed":
            await self.notify_task_completed(
                owner_id=owner_id,
                session_id=session_id,
                task_run_id=task_run_id,
                title=f"Job completed: {job_name}",
                summary=summary or f"Scheduled job '{job_name}' completed successfully.",
                route="scheduled_job",
                metadata={"job_id": job_id, "job_name": job_name, "status": status},
                dedup_key=digest_key,
                publish_session=False,
            )
        elif normalized == "cancelled":
            await self.notify_task_cancelled(
                owner_id=owner_id,
                session_id=session_id,
                task_run_id=task_run_id,
                summary=summary or f"Scheduled job '{job_name}' was cancelled.",
                dedup_key=digest_key,
                publish_session=False,
            )
        elif normalized in {"failed", "timeout", "error"}:
            await self.notify_task_failed(
                owner_id=owner_id,
                session_id=session_id,
                task_run_id=task_run_id,
                summary=summary or f"Scheduled job '{job_name}' finished with status '{status}'.",
                error=str(status),
                dedup_key=digest_key,
                publish_session=False,
            )
        else:
            await self.create_notification(
                user_id=owner_id,
                notification_type="task_completed",
                title=f"Job {status}: {job_name}",
                message=summary[:300] or f"Scheduled job '{job_name}' status: {status}.",
                category="task",
                related_chat_id=session_id or None,
                related_task_id=task_run_id or None,
                metadata={"job_id": job_id, "job_name": job_name, "status": status,
                          "actions": ["open_task"]},
                dedup_key=digest_key,
                publish_session=False,
            )
            return
        # The legacy digest event already served session subscribers.
        # (Persistent digest publication still went to the per-user hub above.)

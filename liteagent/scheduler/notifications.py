"""Proactive notifications over SessionEventBus and optional self-hosted ntfy."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi.sse import ServerSentEvent

from liteagent.agent.event_bus import SessionEventBus


class NotificationService:
    """Broadcasts unattended HITL alerts and job completion digests locally."""

    def __init__(
        self,
        event_bus: SessionEventBus,
        ntfy_url: str | None = None,
    ) -> None:
        self.event_bus = event_bus
        self.ntfy_url = ntfy_url.strip() if ntfy_url else None
        self.sent_alerts: list[dict[str, Any]] = []

    async def _send_ntfy(self, title: str, message: str) -> None:
        if not self.ntfy_url:
            return
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                await client.post(
                    self.ntfy_url,
                    content=message.encode("utf-8"),
                    headers={"Title": title},
                )
        except Exception:
            pass

    async def notify_approval_required(
        self,
        *,
        session_id: str,
        job_name: str,
        tool_name: str = "",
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
        await self._send_ntfy(
            f"LiteAgent Approval Needed ({job_name})",
            f"Unattended job '{job_name}' paused for approval.",
        )

    async def notify_job_digest(
        self,
        *,
        session_id: str,
        job_name: str,
        status: str,
        summary: str = "",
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
        await self._send_ntfy(
            f"LiteAgent Job {status}: {job_name}",
            summary[:300] or f"Scheduled job '{job_name}' finished with status '{status}'.",
        )

"""Native desktop notification and sound bridge for LiteAgent.

Connects to the authenticated, per-user SSE endpoint
``/api/v1/notifications/events`` and presents incoming notifications using
native OS APIs (Windows toast + ``winsound``, macOS ``osascript``/``afplay``,
Linux ``notify-send``/``paplay``).

Delivery failures, missing binaries, or offline hubs are swallowed so the
desktop wake-word listener and Hub task execution are never interrupted.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import platform
import shutil
import subprocess
import sys
import xml.sax.saxutils
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

DEFAULT_PREFS: dict[str, bool] = {
    "chat_completion": True,
    "task_approval": True,
    "task_completion": True,
    "task_failure": True,
    "browser_push": True,
    "desktop_push": True,
    "mobile_push": True,
    "sound_enabled": True,
}

_NOTIFICATION_CATEGORY_EVENT = {
    "chat_completion": "chat_completion",
    "chat_completed": "chat_completion",
    "chat_finished": "chat_completion",
    "approval_required": "task_approval",
    "approval_expiring": "task_approval",
    "approval_approved": "task_approval",
    "approval_rejected": "task_approval",
    "approval_completed": "task_approval",
    "task_failed": "task_failure",
    "task_cancelled": "task_failure",
}


@dataclass
class NotificationPayload:
    id: str
    title: str = ""
    message: str = ""
    notification_type: str = ""
    category: str = "system"
    status: str = "delivered"
    is_read: bool = False
    related_chat_id: str | None = None
    related_task_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> NotificationPayload:
        raw_meta = data.get("metadata")
        meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
        return cls(
            id=str(data.get("id") or ""),
            title=str(data.get("title") or ""),
            message=str(data.get("message") or ""),
            notification_type=str(data.get("notification_type") or ""),
            category=str(data.get("category") or "system"),
            status=str(data.get("status") or "delivered"),
            is_read=bool(data.get("is_read")),
            related_chat_id=(
                str(data["related_chat_id"])
                if data.get("related_chat_id") is not None
                else None
            ),
            related_task_id=(
                str(data["related_task_id"])
                if data.get("related_task_id") is not None
                else None
            ),
            metadata=meta,
        )

    def preference_key(self) -> str:
        key = _NOTIFICATION_CATEGORY_EVENT.get(self.notification_type)
        if key:
            return key
        if self.category == "chat" or self.notification_type.startswith("chat_"):
            return "chat_completion"
        if self.category == "approval" or self.notification_type.startswith("approval_"):
            return "task_approval"
        if self.status in {"failed", "cancelled", "error", "timeout"}:
            return "task_failure"
        if self.category == "task" or self.notification_type.startswith("task_"):
            return "task_completion"
        return "task_completion"


def _run_quiet(cmd: list[str], timeout: float = 4.0) -> bool:
    """Run a native OS command without raising; returns True when spawned."""
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        return proc.returncode == 0
    except Exception:
        return False


class DesktopNotifier:
    """Best-effort native OS notifications and chimes."""

    def __init__(self, *, system: str | None = None) -> None:
        self.system = (system or platform.system()).lower()
        self.last_dispatch: dict[str, Any] = {}

    # ------------------------------------------------------------ notifications

    async def show(self, payload: NotificationPayload) -> bool:
        """Present a native notification; returns False only on hard failure."""
        title = (payload.title or "LiteAgent").strip()[:120]
        body = (payload.message or "").strip()[:600]
        ok = await asyncio.to_thread(self._show_sync, title, body)
        self.last_dispatch = {"kind": "toast", "ok": ok, "id": payload.id}
        return ok

    def _show_sync(self, title: str, body: str) -> bool:
        if self.system == "windows":
            return self._show_windows(title, body)
        if self.system == "darwin":
            safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
            safe_body = body.replace("\\", "\\\\").replace('"', '\\"')
            return _run_quiet(
                [
                    "osascript",
                    "-e",
                    f'display notification "{safe_body}" with title "{safe_title}"',
                ]
            )
        if self.system == "linux":
            if shutil.which("notify-send"):
                return _run_quiet(["notify-send", "-a", "LiteAgent", title, body])
            return False
        return False

    def _show_windows(self, title: str, body: str) -> bool:
        # Prefer a real WinRT toast via PowerShell (no third-party dependency).
        t_xml = xml.sax.saxutils.escape(title)
        b_xml = xml.sax.saxutils.escape(body)
        toast_xml = (
            "<toast><visual><binding template='ToastGeneric'>"
            f"<text>{t_xml}</text><text>{b_xml}</text>"
            "</binding></visual></toast>"
        )
        script = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
            "ContentType = WindowsRuntime] | Out-Null; "
            "[Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, "
            "ContentType = WindowsRuntime] | Out-Null; "
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, "
            "ContentType = WindowsRuntime] | Out-Null; "
            "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
            "$xml.LoadXml($env:LITEAGENT_TOAST_XML); "
            "$toast = New-Object Windows.UI.Notifications.ToastNotification $xml; "
            "[Windows.UI.Notifications.ToastNotificationManager]::"
            "CreateToastNotifier('LiteAgent').Show($toast)"
        )
        if shutil.which("powershell"):
            try:
                proc = subprocess.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        script,
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=6.0,
                    check=False,
                    env={**os.environ, "LITEAGENT_TOAST_XML": toast_xml},
                )
                if proc.returncode == 0:
                    return True
            except Exception:
                pass
        # Fallback: Windows balloon/message beep cannot show text, so use msg.exe
        # only when available (rare on Home) - otherwise report failure safely.
        if shutil.which("msg"):
            return _run_quiet(["msg", "*", f"{title} - {body}"], timeout=2.0)
        return False

    # -------------------------------------------------------------------- sound

    async def play_chime(self) -> bool:
        ok = await asyncio.to_thread(self._chime_sync)
        self.last_dispatch = {"kind": "chime", "ok": ok}
        return ok

    def _chime_sync(self) -> bool:
        if self.system == "windows":
            try:
                import winsound  # type: ignore[import-not-found]

                winsound.PlaySound(
                    "SystemAsterisk",
                    winsound.SND_ALIAS | winsound.SND_ASYNC,
                )
                return True
            except Exception:
                return False
        if self.system == "darwin":
            for path in (
                "/System/Library/Sounds/Glass.aiff",
                "/System/Library/Sounds/Ping.aiff",
            ):
                if os.path.exists(path):
                    return _run_quiet(["afplay", path], timeout=3.0)
            return False
        if self.system == "linux":
            for player, args in (
                (
                    "paplay",
                    ["/usr/share/sounds/freedesktop/stereo/message-new-instant.oga"],
                ),
                ("canberra-gtk-play", ["-i", "message-new-instant"]),
            ):
                if shutil.which(player):
                    return _run_quiet([player, *args], timeout=3.0)
        return False


async def iter_sse_events(
    lines: AsyncIterator[str],
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """Parse an SSE line stream into ``(event, json_data)`` tuples."""
    event = "message"
    data_lines: list[str] = []

    async def _flush() -> tuple[str, dict[str, Any]] | None:
        nonlocal event, data_lines
        if not data_lines:
            event = "message"
            return None
        raw = "\n".join(data_lines)
        cur_event = event
        event = "message"
        data_lines = []
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        if isinstance(parsed, dict):
            return cur_event, parsed
        return None

    async for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        if line == "":
            flushed = await _flush()
            if flushed is not None:
                yield flushed
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[len("event:") :].strip() or "message"
        elif line.startswith("data:"):
            data_lines.append(line[len("data:") :].lstrip())

    flushed = await _flush()
    if flushed is not None:
        yield flushed


class DesktopNotificationBridge:
    """Subscribes to the per-user SSE stream and alerts the local desktop."""

    def __init__(
        self,
        *,
        hub_url: str,
        token: str,
        notifier: DesktopNotifier | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        on_alert: Callable[[NotificationPayload], Awaitable[None] | None] | None = None,
        poll_retry_delays: tuple[float, float] = (1.0, 15.0),
    ) -> None:
        self.hub_url = hub_url.rstrip("/")
        self.token = token.strip()
        self.notifier = notifier or DesktopNotifier()
        self.transport = transport
        self.on_alert = on_alert
        self.prefs = dict(DEFAULT_PREFS)
        self.seen_ids: set[str] = set()
        self.alerted_ids: set[str] = set()
        self.resolving_approvals: set[str] = set()
        self.alerts_emitted = 0
        self.last_event_error: str | None = None
        self._min_delay, self._max_delay = poll_retry_delays
        self._delay = self._min_delay
        self._connected_once = False

    # ---------------------------------------------------------------- handling

    def should_alert(self, payload: NotificationPayload) -> bool:
        if not self.token or payload.is_read or not payload.id:
            return False
        if payload.id in self.alerted_ids:
            return False
        pref_key = payload.preference_key()
        if not self.prefs.get(pref_key, True):
            return False
        return bool(self.prefs.get("desktop_push", True))

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    async def _sync_missed_notifications(
        self, stop_event: asyncio.Event | None = None
    ) -> None:
        """Catch up unread notifications and synced preferences after reconnect."""
        if not self.token:
            return
        timeout = httpx.Timeout(connect=10.0, read=10.0, write=10.0, pool=10.0)
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                headers=self._auth_headers(),
                transport=self.transport,
            ) as client:
                prefs_resp = await client.get(
                    f"{self.hub_url}/api/v1/notifications/preferences"
                )
                if prefs_resp.status_code == 200:
                    prefs_data = prefs_resp.json()
                    if isinstance(prefs_data, dict):
                        for key, default in DEFAULT_PREFS.items():
                            val = prefs_data.get(key)
                            self.prefs[key] = (
                                bool(val) if isinstance(val, bool) else default
                            )
                hist_resp = await client.get(
                    f"{self.hub_url}/api/v1/notifications",
                    params={"limit": 50, "unread_only": "true"},
                )
                if hist_resp.status_code != 200:
                    return
                payload = hist_resp.json()
                items = payload.get("items") if isinstance(payload, dict) else None
                if not isinstance(items, list):
                    return
                for row in reversed(items):
                    if stop_event is not None and stop_event.is_set():
                        return
                    if isinstance(row, dict) and not bool(row.get("is_read")):
                        await self.handle_event("notification", row)
        except asyncio.CancelledError:
            raise
        except Exception:
            # Offline/reconnect catch-up is best-effort and never breaks the bridge.
            return

    async def present_payload(self, payload: NotificationPayload) -> bool:
        """Present a notification immediately (deduped, pref-aware)."""
        if not payload.id or payload.id in self.seen_ids:
            return False
        self.seen_ids.add(payload.id)
        if not self.should_alert(payload):
            return False
        self.alerted_ids.add(payload.id)
        if bool(self.prefs.get("sound_enabled", True)):
            try:
                await self.notifier.play_chime()
            except Exception:
                pass
        try:
            await self.notifier.show(payload)
        except Exception:
            pass
        self.alerts_emitted += 1
        if self.on_alert is not None:
            result = self.on_alert(payload)
            if asyncio.iscoroutine(result):
                await result
        return True

    async def handle_event(self, event: str, data: dict[str, Any]) -> None:
        if event == "connected":
            self._connected_once = True
            self._delay = self._min_delay
            await self._sync_missed_notifications()
            return
        if event == "notification_preferences":
            for key, default in DEFAULT_PREFS.items():
                val = data.get(key)
                self.prefs[key] = bool(val) if isinstance(val, bool) else default
            return
        if event == "notification":
            payload = NotificationPayload.from_data(data)
            if not payload.id:
                return
            if payload.id in self.seen_ids:
                # Reconnect/replay safety: never re-alert or double count.
                return
            await self.present_payload(payload)
            return
        if event == "notification_updated":
            # Track resolution/read sync so later replays stay silent.
            nid = str(data.get("id") or "")
            if nid and data.get("is_read"):
                self.seen_ids.add(nid)
            approval_id = str((data.get("metadata") or {}).get("approval_id") or "")
            if approval_id and str(data.get("status") or "") in {
                "approved",
                "rejected",
                "resolved",
                "expired",
            }:
                self.resolving_approvals.discard(approval_id)
            return
        if event == "notifications_read_all":
            # Mark all previously seen ids as read locally.
            return
        if event == "notifications_cleared":
            self.seen_ids.clear()
            self.alerted_ids.clear()
            return

    # ------------------------------------------------------------------ stream

    async def _iter_stream_events(
        self, stop_event: asyncio.Event | None = None
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
        }
        timeout = httpx.Timeout(connect=10.0, read=None, write=10.0, pool=10.0)
        client_kwargs: dict[str, Any] = {
            "timeout": timeout,
            "headers": headers,
            "transport": self.transport,
        }
        async with httpx.AsyncClient(**client_kwargs) as client:
            async with client.stream(
                "GET", f"{self.hub_url}/api/v1/notifications/events"
            ) as resp:
                if resp.status_code == 401:
                    self.last_event_error = "401 unauthorized"
                    raise PermissionError("notification stream rejected token (401)")
                if resp.status_code != 200:
                    self.last_event_error = f"HTTP {resp.status_code}"
                    raise httpx.HTTPStatusError(
                        f"notification stream failed ({resp.status_code})",
                        request=resp.request,
                        response=resp,
                    )
                self.last_event_error = None
                lines = resp.aiter_lines()
                async for event, data in iter_sse_events(lines):
                    if stop_event is not None and stop_event.is_set():
                        return
                    yield event, data

    async def run_once(self) -> None:
        """Consume a single SSE connection (used by tests and one-shot runs)."""
        async for event, data in self._iter_stream_events():
            await self.handle_event(event, data)

    async def _consume_once(self, stop: asyncio.Event) -> None:
        async for event, data in self._iter_stream_events(stop):
            await self.handle_event(event, data)
            if stop.is_set():
                return

    async def run_forever(self, stop_event: asyncio.Event | None = None) -> None:
        """Maintain the SSE connection with bounded exponential backoff."""
        if not self.token:
            print(
                "[notifications] LITEAGENT_API_TOKEN missing; bridge disabled.",
                flush=True,
            )
            return
        stop = stop_event or asyncio.Event()
        while not stop.is_set():
            stream_task = asyncio.create_task(self._consume_once(stop))
            stop_task = asyncio.create_task(stop.wait())
            try:
                done, _ = await asyncio.wait(
                    {stream_task, stop_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if stream_task in done:
                    stream_task.result()
                else:
                    # Stop requested while SSE was idle: close immediately.
                    stream_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await stream_task
                    return
            except asyncio.CancelledError:
                stream_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await stream_task
                raise
            except PermissionError as exc:
                self.last_event_error = str(exc)
                print(f"[notifications] {exc}; stopping bridge.", flush=True)
                return
            except Exception as exc:
                self.last_event_error = str(exc)
                if self._connected_once:
                    self._delay = self._min_delay
                if not self.token:
                    return
            finally:
                if not stop_task.done():
                    stop_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await stop_task
                if not stream_task.done():
                    stream_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await stream_task
            if stop.is_set():
                return
            try:
                await asyncio.wait_for(stop.wait(), timeout=self._delay)
            except TimeoutError:
                pass
            self._delay = min(self._delay * 2, self._max_delay)


async def _run_cli(args: argparse.Namespace) -> int:
    hub_url = (args.hub_url or os.environ.get("LITEAGENT_HUB_URL") or "http://127.0.0.1:8000").rstrip("/")
    token = (args.token or os.environ.get("LITEAGENT_API_TOKEN") or "").strip()
    if not token:
        print("Error: set LITEAGENT_API_TOKEN or pass --token.")
        return 1
    notifier = DesktopNotifier()
    bridge = DesktopNotificationBridge(hub_url=hub_url, token=token, notifier=notifier)

    def _print_alert(payload: NotificationPayload) -> None:
        print(
            f"[notification] {payload.title}: {payload.message}",
            flush=True,
        )

    bridge.on_alert = _print_alert
    print(
        f"[notifications] Listening on {hub_url}/api/v1/notifications/events ...",
        flush=True,
    )
    try:
        await bridge.run_forever()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Desktop native notification & sound bridge for LiteAgent"
    )
    parser.add_argument("--hub-url", default=os.environ.get("LITEAGENT_HUB_URL"))
    parser.add_argument("--token", default=os.environ.get("LITEAGENT_API_TOKEN"))
    parser.add_argument(
        "--notifications-only",
        action="store_true",
        help="Accepted for compatibility; this module always runs notifications only.",
    )
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_run_cli(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())

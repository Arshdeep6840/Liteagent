"""Real functional notification tests (live Uvicorn, SQLite WAL, real SSE + native bridge).

No notification logic is mocked: these tests boot the real database schema, services,
routers, MCP stdio servers, SSE streams, and (on Windows) real native toast dispatch.
External Web Push / FCM delivery attempts run for real and are asserted as failed when
credentials/keys are absent, never reported as delivered.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import platform
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from liteagent.agent.approvals import ApprovalManager
from liteagent.agent.event_bus import SessionEventBus
from liteagent.agent.mcp_client import MCPClientManager
from liteagent.agent.runtime import AgentRuntime
from liteagent.api import (
    approvals,
    chat,
    control,
    events,
    health,
    jobs,
    notifications,
    permissions,
    sessions,
    tokens,
)
from liteagent.config import Settings, get_settings
from liteagent.db import Database
from liteagent.desktop.notifications import (
    DesktopNotificationBridge,
    DesktopNotifier,
    NotificationPayload,
)
from liteagent.main import CLIENT_DIR
from liteagent.scheduler import ProactiveScheduler
from liteagent.scheduler.notifications import NotificationService
from tests.test_api_stream import REPO_ROOT, TEST_TOKEN, _live_server

MASTER_HEADERS = {"Authorization": f"Bearer {TEST_TOKEN}"}


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _build_notify_app(
    tmp_path: Path,
    *,
    model_factory: Any = None,
    approval_timeout: float = 10.0,
    ntfy_url: str | None = None,
    mount_client: bool = False,
) -> tuple[FastAPI, Settings]:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    mcp_cfg = tmp_path / "mcp_servers.json"
    mcp_cfg.write_text(
        json.dumps(
            {
                "servers": {
                    "workspace_fs": {
                        "transport": "stdio",
                        "command": "python",
                        "args": [str(REPO_ROOT / "mcp_servers" / "workspace_fs.py")],
                        "enabled": True,
                        "tool_tiers": {
                            "list_files": 0,
                            "read_file": 0,
                            "write_file": 1,
                        },
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    settings = Settings(
        api_token=TEST_TOKEN,
        db_path=tmp_path / "notify.db",
        workspace_root=ws,
        mcp_config_path=mcp_cfg,
        approval_timeout_seconds=approval_timeout,
        ntfy_url=ntfy_url,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(db_path=settings.db_path)
        journal_mode = await db.initialize()
        event_bus = SessionEventBus()
        svc = NotificationService(
            event_bus=event_bus,
            ntfy_url=settings.ntfy_url,
            db=db,
            retry_interval_seconds=30.0,
        )
        await svc.start()
        approval_manager = ApprovalManager(
            db=db,
            default_timeout_seconds=settings.approval_timeout_seconds,
            notifications=svc,
        )
        mcp_client = MCPClientManager(
            settings=settings,
            db=db,
            approval_manager=approval_manager,
        )
        await mcp_client.initialize()
        runtime = AgentRuntime(
            settings=settings,
            db=db,
            mcp_client=mcp_client,
            event_bus=event_bus,
            model_factory=model_factory,
            notifications=svc,
        )
        scheduler = ProactiveScheduler(
            settings=settings,
            db=db,
            runtime=runtime,
            rag_store=None,  # type: ignore[arg-type]
            watch_dirs=[],
            notifications=svc,
        )
        await scheduler.start()
        app.state.settings = settings
        app.state.db = db
        app.state.journal_mode = journal_mode
        app.state.event_bus = event_bus
        app.state.notifications = svc
        app.state.approval_manager = approval_manager
        app.state.mcp_client = mcp_client
        app.state.runtime = runtime
        app.state.scheduler = scheduler
        try:
            yield
        finally:
            await svc.close()
            await scheduler.close()
            await runtime.close()
            await mcp_client.close()

    app = FastAPI(lifespan=lifespan)
    app.dependency_overrides[get_settings] = lambda: settings
    app.include_router(health.router)
    app.include_router(sessions.router)
    app.include_router(chat.router)
    app.include_router(approvals.router)
    app.include_router(events.router)
    app.include_router(notifications.router)
    app.include_router(jobs.router)
    app.include_router(tokens.router)
    app.include_router(permissions.router)
    app.include_router(control.router)
    if mount_client and CLIENT_DIR.is_dir():
        app.mount("/", StaticFiles(directory=CLIENT_DIR, html=True), name="client")
    return app, settings


# --------------------------------------------------------------------- helpers


class SseCollector:
    """Reads a live SSE endpoint in the background and exposes parsed events."""

    def __init__(self, base_url: str, token: str) -> None:
        self.base_url = base_url
        self.token = token
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.connected = asyncio.Event()
        self.changed = asyncio.Event()
        self.status: int | None = None
        self.error: BaseException | None = None
        self._task: asyncio.Task[None] | None = None

    async def start(self, *, wait_connected: bool = True, timeout: float = 6.0) -> None:  # noqa: ASYNC109
        self._task = asyncio.create_task(self._run())
        if wait_connected:
            await asyncio.wait_for(self.connected.wait(), timeout)

    async def _run(self) -> None:
        timeout = httpx.Timeout(30.0, connect=5.0, read=None, write=10.0, pool=10.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "GET",
                    f"{self.base_url}/api/v1/notifications/events",
                    headers={**_auth(self.token), "Accept": "text/event-stream"},
                ) as resp:
                    self.status = resp.status_code
                    if resp.status_code != 200:
                        self.connected.set()
                        return
                    event = "message"
                    data_lines: list[str] = []
                    async for raw in resp.aiter_lines():
                        line = raw.strip()
                        if line == "":
                            if data_lines:
                                try:
                                    data = json.loads("\n".join(data_lines))
                                except ValueError:
                                    data = None
                                if isinstance(data, dict):
                                    self.events.append((event, data))
                                    if event == "connected" and not self.connected.is_set():
                                        self.connected.set()
                                    self.changed.set()
                            event = "message"
                            data_lines = []
                            continue
                        if line.startswith(":"):
                            continue
                        if line.startswith("event:"):
                            event = line[6:].strip() or "message"
                        elif line.startswith("data:"):
                            data_lines.append(line[5:].strip())
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - surfaced in tests
            self.error = exc
        finally:
            self.connected.set()

    async def wait_for(
        self,
        predicate: Callable[[tuple[str, dict[str, Any]]], bool],
        *,
        timeout: float = 8.0,  # noqa: ASYNC109
        description: str = "event",
    ) -> tuple[str, dict[str, Any]]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            self.changed.clear()
            for item in list(self.events):
                if predicate(item):
                    return item
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise AssertionError(
                    f"Timed out waiting for SSE {description}; events={self.events!r} "
                    f"status={self.status} error={self.error!r}"
                )
            try:
                await asyncio.wait_for(self.changed.wait(), timeout=min(remaining, 0.3))
            except TimeoutError:
                pass

    def count(self, predicate: Callable[[tuple[str, dict[str, Any]]], bool]) -> int:
        return sum(1 for item in list(self.events) if predicate(item))

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
        self._task = None


async def _run_chat(
    client: httpx.AsyncClient,
    token: str,
    prompt: str,
    *,
    session_id: str | None = None,
    on_event: Callable[[str, dict[str, Any]], Any] | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    payload: dict[str, Any] = {"prompt": prompt}
    if session_id:
        payload["session_id"] = session_id
    async with client.stream(
        "POST", "/api/v1/chat/stream", headers=_auth(token), json=payload
    ) as resp:
        assert resp.status_code == 200, await resp.aread()
        cur = "message"
        async for raw in resp.aiter_lines():
            line = raw.strip()
            if line.startswith("event:"):
                cur = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())
                events.append((cur, data))
                if on_event is not None:
                    result = on_event(cur, data)
                    if asyncio.iscoroutine(result):
                        await result
    return events


async def _wait_until(
    fetch: Callable[[], Any],
    predicate: Callable[[Any], bool],
    *,
    timeout: float = 8.0,  # noqa: ASYNC109
    interval: float = 0.05,
    description: str = "condition",
) -> Any:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    last: Any = None
    while True:
        result = fetch()
        if asyncio.iscoroutine(result):
            result = await result
        last = result
        if predicate(last):
            return last
        if loop.time() >= deadline:
            raise AssertionError(
                f"Timed out waiting for {description}; last={last!r}"
            )
        await asyncio.sleep(interval)


async def _list(client: httpx.AsyncClient, token: str, **params: Any) -> dict[str, Any]:
    resp = await client.get("/api/v1/notifications", headers=_auth(token), params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _make_personal_token(client: httpx.AsyncClient, label: str) -> tuple[str, str]:
    resp = await client.post("/api/v1/tokens/generate", json={"label": label})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return str(body["token"]), str(body["user_id"])


# ------------------------------------------------------------------- scenarios


async def test_chat_completion_live_sse_history_preferences_and_dedup(
    tmp_path: Path,
) -> None:
    async def stream_fn(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        yield "Hello "
        yield "from notifications!"

    app, _ = _build_notify_app(
        tmp_path, model_factory=lambda _m: FunctionModel(stream_function=stream_fn)
    )
    async with app.router.lifespan_context(app):
        async with _live_server(app) as base_url:
            collector = SseCollector(base_url, TEST_TOKEN)
            await collector.start()
            try:
                connected = await collector.wait_for(
                    lambda ev: ev[0] == "connected", description="connected"
                )
                assert connected[1]["user_id"] == "local-owner"
                assert connected[1]["unread_count"] == 0

                async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
                    chat_events = await _run_chat(client, TEST_TOKEN, "Say hello")
                    done = next(data for event, data in chat_events if event == "done")
                    done_id = str(done["task_run_id"])
                    done_session = str(done["session_id"])

                    notif_ev = await collector.wait_for(
                        lambda ev: ev[0] == "notification"
                        and ev[1].get("task_run_id") is None
                        and ev[1].get("related_task_id") == done_id,
                        description="chat completion notification",
                    )
                    item = notif_ev[1]
                    assert item["title"] == "Response ready"
                    assert item["notification_type"] == "chat_completed"
                    assert item["category"] == "chat"
                    assert item["related_chat_id"] == done_session
                    assert item["related_task_id"] == done_id
                    assert item["is_read"] is False
                    assert "open_chat" in item["metadata"]["actions"]
                    assert "Hello from notifications!" in item["message"]

                    listing = await _list(client, TEST_TOKEN)
                    assert listing["unread_count"] == 1
                    assert [i["id"] for i in listing["items"]] == [item["id"]]

                    chat_filter = await _list(client, TEST_TOKEN, filter="chat")
                    assert chat_filter["unread_count"] == 1
                    assert len(chat_filter["items"]) == 1
                    assert (await _list(client, TEST_TOKEN, filter="approvals"))["items"] == []

                    unread_resp = await client.get(
                        "/api/v1/notifications/unread-count", headers=MASTER_HEADERS
                    )
                    assert unread_resp.json()["unread_count"] == 1

                    # Retried/duplicate task completion must reuse the persisted row, no SSE replay.
                    dupe = await app.state.notifications.notify_chat_completed(
                        owner_id="local-owner",
                        session_id=done_session,
                        task_run_id=done_id,
                        preview="duplicate attempt",
                        route="default",
                    )
                    assert dupe is not None and dupe["id"] == item["id"]
                    await asyncio.sleep(0.2)
                    assert (
                        collector.count(
                            lambda ev: ev[0] == "notification"
                            and ev[1].get("id") == item["id"]
                        )
                        == 1
                    )
                    assert (await _list(client, TEST_TOKEN))["unread_count"] == 1

                    # Preference toggles sync live over SSE and suppress future chat notifications.
                    patch = await client.patch(
                        "/api/v1/notifications/preferences",
                        headers=MASTER_HEADERS,
                        json={"chat_completion": False},
                    )
                    assert patch.status_code == 200
                    assert patch.json()["chat_completion"] is False
                    pref_ev = await collector.wait_for(
                        lambda ev: ev[0] == "notification_preferences"
                        and ev[1].get("chat_completion") is False,
                        description="preference sync event",
                    )
                    assert pref_ev[1]["sound_enabled"] is True

                    second = await _run_chat(client, TEST_TOKEN, "Say hello again")
                    assert any(event == "done" for event, _ in second)
                    await asyncio.sleep(0.2)
                    assert (await _list(client, TEST_TOKEN))["unread_count"] == 1
                    assert (
                        collector.count(lambda ev: ev[0] == "notification") == 1
                    )

                    # Re-enabling preferences restores delivery for the next completion.
                    restore = await client.patch(
                        "/api/v1/notifications/preferences",
                        headers=MASTER_HEADERS,
                        json={"chat_completion": True},
                    )
                    assert restore.status_code == 200
                    assert restore.json()["chat_completion"] is True
                    await _run_chat(client, TEST_TOKEN, "Say hello third time")
                    await collector.wait_for(
                        lambda ev: ev[0] == "notification"
                        and ev[1].get("notification_type") == "chat_completed"
                        and ev[1].get("id") != item["id"],
                        description="restored chat notification",
                    )
                    assert (await _list(client, TEST_TOKEN))["unread_count"] == 2
            finally:
                await collector.stop()


async def test_agent_workflow_and_scheduled_job_completion_notifications(
    tmp_path: Path,
) -> None:
    async def tool_fn(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="read_file", json_args=json.dumps({"path": "note.txt"})
                )
            }
        else:
            yield "Nightly report summary ready"

    app, settings = _build_notify_app(
        tmp_path, model_factory=lambda _m: FunctionModel(stream_function=tool_fn)
    )
    async with app.router.lifespan_context(app):
        (settings.workspace_root / "note.txt").write_text(
            "quarterly numbers", encoding="utf-8"
        )
        async with _live_server(app) as base_url:
            async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
                # 1) Long-running agent workflow with a Tier-0 MCP tool => task_completed.
                events_out = await _run_chat(client, TEST_TOKEN, "Read my note file")
                done = next(data for event, data in events_out if event == "done")
                assert done["status"] == "completed"
                workflow = await _wait_until(
                    lambda: _list(client, TEST_TOKEN, filter="all"),
                    lambda res: any(
                        i["notification_type"] == "task_completed"
                        and i["related_task_id"] == done["task_run_id"]
                        for i in res["items"]
                    ),
                    description="workflow completed notification",
                )
                wf_item = next(
                    i
                    for i in workflow["items"]
                    if i["related_task_id"] == done["task_run_id"]
                )
                assert wf_item["title"] == "Agent workflow completed"
                assert wf_item["category"] == "task"
                assert wf_item["metadata"]["tools_used"] is True
                assert wf_item["metadata"]["output_ready"] is True
                assert "open_task" in wf_item["metadata"]["actions"]
                assert wf_item["related_chat_id"] == done["session_id"]
                assert "Nightly report summary ready" in wf_item["message"]

                task_filter = await _list(client, TEST_TOKEN, filter="tasks")
                assert any(i["id"] == wf_item["id"] for i in task_filter["items"])
                chat_filter = await _list(client, TEST_TOKEN, filter="chat")
                assert all(i["id"] != wf_item["id"] for i in chat_filter["items"])

                # 2) Scheduled background job completes successfully => job digest notification.
                create = await client.post(
                    "/api/v1/jobs",
                    headers=MASTER_HEADERS,
                    json={
                        "name": "Nightly report",
                        "cron_expr": "0 3 * * *",
                        "prompt": "Prepare nightly report",
                    },
                )
                assert create.status_code == 201, create.text
                job_id = create.json()["id"]
                trigger = await client.post(
                    f"/api/v1/jobs/{job_id}/run", headers=MASTER_HEADERS
                )
                assert trigger.status_code == 202, trigger.text
                task_run_id = trigger.json()["task_run_id"]
                assert task_run_id

                digest_listing = await _wait_until(
                    lambda: _list(client, TEST_TOKEN, limit=100),
                    lambda res: any(
                        i["metadata"].get("job_id") == job_id
                        and i["notification_type"] == "task_completed"
                        for i in res["items"]
                    ),
                    timeout=10.0,
                    description="scheduled job completion notification",
                )
                digest = next(
                    i
                    for i in digest_listing["items"]
                    if i["metadata"].get("job_id") == job_id
                )
                assert digest["title"] == "Job completed: Nightly report"
                assert digest["category"] == "task"
                assert digest["related_task_id"] == task_run_id
                assert digest["related_chat_id"]
                assert digest["metadata"]["route"] == "scheduled_job"
                assert digest["metadata"]["status"] == "completed"
                assert digest["metadata"]["output_ready"] is True

                # Long-lived workflow task run reached completed state in SQLite.
                task_resp = await client.get(
                    f"/api/v1/tasks/{task_run_id}", headers=MASTER_HEADERS
                )
                assert task_resp.status_code == 200
                assert task_resp.json()["status"] == "completed"

                # Dedup: re-running digest creation for the same run does not duplicate rows.
                await app.state.notifications.notify_job_digest(
                    session_id=str(digest["related_chat_id"]),
                    job_name="Nightly report",
                    status="completed",
                    summary="Nightly report summary ready",
                    owner_id="local-owner",
                    job_id=job_id,
                    task_run_id=task_run_id,
                )
                listing = await _list(client, TEST_TOKEN, limit=100)
                matching = [
                    i
                    for i in listing["items"]
                    if i["metadata"].get("job_id") == job_id
                    and i["notification_type"] == "task_completed"
                ]
                assert len(matching) == 1
                assert matching[0]["id"] == digest["id"]


async def test_task_failure_cancellation_and_delivery_failure_isolation(
    tmp_path: Path,
) -> None:
    # 1) Model failure notification.
    async def failing_fn(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        raise RuntimeError("synthetic model explosion")
        yield ""  # pragma: no cover

    app_fail, _ = _build_notify_app(
        tmp_path / "fail",
        model_factory=lambda _m: FunctionModel(stream_function=failing_fn),
    )
    async with app_fail.router.lifespan_context(app_fail):
        async with _live_server(app_fail) as base_url:
            async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
                events_out = await _run_chat(client, TEST_TOKEN, "Trigger failure")
                ev_names = [e for e, _ in events_out]
                assert "error" in ev_names
                done = next(data for event, data in events_out if event == "done")
                assert done["status"] == "failed"
                listing = await _wait_until(
                    lambda: _list(client, TEST_TOKEN),
                    lambda res: any(
                        i["notification_type"] == "task_failed"
                        and i["related_task_id"] == done["task_run_id"]
                        for i in res["items"]
                    ),
                    description="task failed notification",
                )
                failed = next(
                    i
                    for i in listing["items"]
                    if i["notification_type"] == "task_failed"
                    and i["related_task_id"] == done["task_run_id"]
                )
                assert failed["title"] == "Task failed"
                assert failed["category"] == "task"
                assert "synthetic model explosion" in failed["message"]
                assert "synthetic model explosion" in failed["metadata"]["error"]
                assert "open_task" in failed["metadata"]["actions"]

    # 2) User cancellation notification (real cancel endpoint mid-stream).
    async def slow_fn(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        yield "start "
        await asyncio.sleep(5.0)
        yield "never"  # pragma: no cover

    app_cancel, _ = _build_notify_app(
        tmp_path / "cancel",
        model_factory=lambda _m: FunctionModel(stream_function=slow_fn),
    )
    async with app_cancel.router.lifespan_context(app_cancel):
        async with _live_server(app_cancel) as base_url:
            async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
                cancelled_run: dict[str, str] = {}

                async def on_event(event: str, data: dict[str, Any]) -> None:
                    if event == "status" and "task_run_id" not in cancelled_run:
                        cancelled_run["task_run_id"] = str(data["task_run_id"])
                        resp = await client.post(
                            f"/api/v1/tasks/{data['task_run_id']}/cancel",
                            headers=MASTER_HEADERS,
                        )
                        assert resp.status_code == 200
                        assert resp.json()["cancelled"] is True
                        await asyncio.sleep(0.05)

                with contextlib.suppress(Exception):
                    await _run_chat(client, TEST_TOKEN, "Long running task", on_event=on_event)
                cancelled_task = cancelled_run["task_run_id"]
                listing = await _wait_until(
                    lambda: _list(client, TEST_TOKEN),
                    lambda res: any(
                        i["notification_type"] == "task_cancelled"
                        and i["related_task_id"] == cancelled_task
                        for i in res["items"]
                    ),
                    timeout=6.0,
                    description="task cancelled notification",
                )
                cancelled_item = next(
                    i
                    for i in listing["items"]
                    if i["notification_type"] == "task_cancelled"
                )
                assert cancelled_item["title"] == "Task cancelled"
                assert cancelled_item["category"] == "task"
                assert "open_chat" in cancelled_item["metadata"]["actions"]

    # 3) External delivery failure (unreachable ntfy) must never break task execution.
    async def plain_fn(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        yield "Task completed even though ntfy is down"

    app_iso, _ = _build_notify_app(
        tmp_path / "iso",
        model_factory=lambda _m: FunctionModel(stream_function=plain_fn),
        ntfy_url="http://127.0.0.1:9/unreachable-ntfy",
    )
    async with app_iso.router.lifespan_context(app_iso):
        async with _live_server(app_iso) as base_url:
            async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
                events_out = await _run_chat(client, TEST_TOKEN, "Say hello with bad ntfy")
                done = next(data for event, data in events_out if event == "done")
                assert done["status"] == "completed"
                listing = await _wait_until(
                    lambda: _list(client, TEST_TOKEN),
                    lambda res: any(
                        i["notification_type"] == "chat_completed"
                        and i["related_task_id"] == done["task_run_id"]
                        for i in res["items"]
                    ),
                    description="in-app notification despite ntfy failure",
                )
                item = next(
                    i
                    for i in listing["items"]
                    if i["related_task_id"] == done["task_run_id"]
                )
                deliveries = await _wait_until(
                    lambda: app_iso.state.db.list_notification_deliveries(
                        user_id="local-owner", limit=100
                    ),
                    lambda rows: any(
                        d["notification_id"] == item["id"] and d["channel"] == "ntfy"
                        for d in rows
                    ),
                    description="ntfy failure recorded",
                )
                ntfy_row = next(
                    d
                    for d in deliveries
                    if d["notification_id"] == item["id"] and d["channel"] == "ntfy"
                )
                assert ntfy_row["status"] == "failed"
                assert ntfy_row["last_error"] == "ntfy_endpoint_unreachable"


async def test_approval_notifications_actions_security_and_replay(tmp_path: Path) -> None:
    async def write_fn(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="write_file",
                    json_args='{"path": "secure.txt", "content": "approved content"}',
                )
            }
        else:
            yield "Write finished"

    app, settings = _build_notify_app(
        tmp_path, model_factory=lambda _m: FunctionModel(stream_function=write_fn)
    )
    async with app.router.lifespan_context(app):
        async with _live_server(app) as base_url:
            async with httpx.AsyncClient(base_url=base_url, timeout=40.0) as client:
                token_a, user_a = await _make_personal_token(client, "Alice")
                token_b, user_b = await _make_personal_token(client, "Bob")
                assert user_a != user_b

                collector_a = SseCollector(base_url, token_a)
                collector_b = SseCollector(base_url, token_b)
                await collector_a.start()
                await collector_b.start()
                try:
                    # Run approval round 1 for Alice in the background.
                    chat_task = asyncio.create_task(
                        _run_chat(client, token_a, "Write secure.txt")
                    )

                    pending = await _wait_until(
                        lambda: client.get(
                            "/api/v1/approvals/pending", headers=_auth(token_a)
                        ),
                        lambda r: r.status_code == 200 and len(r.json()["items"]) == 1,
                        description="pending approval for Alice",
                    )
                    approval = pending.json()["items"][0]
                    approval_id = str(approval["approval_id"])
                    assert approval["tool_name"] == "write_file"
                    assert approval["session_id"]

                    # Notification exists for Alice only, with Approve/Reject actions.
                    notif_ev = await collector_a.wait_for(
                        lambda ev: ev[0] == "notification"
                        and ev[1].get("notification_type") == "approval_required"
                        and ev[1].get("metadata", {}).get("approval_id") == approval_id,
                        description="approval required notification",
                    )
                    req_item = notif_ev[1]
                    assert req_item["category"] == "approval"
                    assert "write_file" in req_item["title"]
                    assert req_item["metadata"]["actions"] == ["approve", "reject"]
                    assert req_item["metadata"]["expires_at"]
                    assert req_item["related_chat_id"] == approval["session_id"]
                    assert req_item["related_task_id"] == approval["task_run_id"]
                    assert "approve" in req_item["actions"]
                    assert "reject" in req_item["actions"]

                    alice_list = await _list(client, token_a, filter="approvals")
                    assert alice_list["unread_count"] == 1
                    assert any(i["id"] == req_item["id"] for i in alice_list["items"])

                    # Cross-user isolation: Bob cannot list, view, or decide Alice's approval.
                    bob_pending = await client.get(
                        "/api/v1/approvals/pending", headers=_auth(token_b)
                    )
                    assert bob_pending.status_code == 200
                    assert bob_pending.json()["items"] == []
                    bob_list = await _list(client, token_b)
                    assert bob_list["unread_count"] == 0 and bob_list["items"] == []
                    steal = await client.post(
                        f"/api/v1/approvals/{approval_id}",
                        headers=_auth(token_b),
                        json={"decision": "approve", "nonce": "bob-steal"},
                    )
                    assert steal.status_code == 404
                    assert (await _list(client, token_b))["items"] == []
                    # Alice's approval is still pending after Bob's attempt.
                    still_pending = await client.get(
                        "/api/v1/approvals/pending", headers=_auth(token_a)
                    )
                    assert len(still_pending.json()["items"]) == 1

                    # Replay protection: first decision with a nonce succeeds once.
                    nonce = "alice-approve-nonce-001"
                    decide = await client.post(
                        f"/api/v1/approvals/{approval_id}",
                        headers=_auth(token_a),
                        json={"decision": "approve", "nonce": nonce},
                    )
                    assert decide.status_code == 200, decide.text
                    assert decide.json()["status"] == "approved"

                    replay = await client.post(
                        f"/api/v1/approvals/{approval_id}",
                        headers=_auth(token_a),
                        json={"decision": "approve", "nonce": nonce},
                    )
                    assert replay.status_code == 409

                    chat_events = await chat_task
                    done = next(d for e, d in chat_events if e == "done")
                    assert done["task_run_id"] == approval["task_run_id"]
                    assert (
                        settings.workspace_root / "secure.txt"
                    ).read_text(encoding="utf-8") == "approved content"

                    # Approved-task started + completed notifications are delivered live.
                    await collector_a.wait_for(
                        lambda ev: ev[0] == "notification"
                        and ev[1].get("notification_type") == "approval_approved"
                        and ev[1].get("metadata", {}).get("approval_id") == approval_id,
                        description="approval approved notification",
                    )
                    completed_ev = await collector_a.wait_for(
                        lambda ev: ev[0] == "notification"
                        and ev[1].get("notification_type") == "approval_completed"
                        and ev[1].get("metadata", {}).get("approval_id") == approval_id,
                        description="approval completed notification",
                    )
                    completed = completed_ev[1]
                    assert completed["category"] == "approval"
                    assert completed["metadata"]["ok"] is True
                    assert "secure.txt" in completed["message"]
                    assert collector_b.count(lambda ev: ev[0] == "notification") == 0

                    # Audit trail records approved decision + auto execution.
                    audits = await app.state.db.list_tool_audit(approval["task_run_id"])
                    assert audits[0]["approval_status"] == "approved"

                    # Round 2: reject action + cross-approval nonce replay protection.
                    chat_task2 = asyncio.create_task(
                        _run_chat(client, token_a, "Write secure.txt again")
                    )
                    pending2 = await _wait_until(
                        lambda: client.get(
                            "/api/v1/approvals/pending", headers=_auth(token_a)
                        ),
                        lambda r: r.status_code == 200 and len(r.json()["items"]) == 1,
                        description="second pending approval",
                    )
                    approval2 = pending2.json()["items"][0]
                    approval_id2 = str(approval2["approval_id"])
                    await collector_a.wait_for(
                        lambda ev: ev[0] == "notification"
                        and ev[1].get("notification_type") == "approval_required"
                        and ev[1].get("metadata", {}).get("approval_id") == approval_id2,
                        description="second approval notification",
                    )

                    # Reusing Alice's already-used nonce on a new approval is rejected.
                    reuse = await client.post(
                        f"/api/v1/approvals/{approval_id2}",
                        headers=_auth(token_a),
                        json={"decision": "reject", "nonce": nonce},
                    )
                    assert reuse.status_code == 409
                    assert (
                        await client.get(
                            "/api/v1/approvals/pending", headers=_auth(token_a)
                        )
                    ).json()["items"]

                    reject = await client.post(
                        f"/api/v1/approvals/{approval_id2}",
                        headers=_auth(token_a),
                        json={"decision": "reject", "nonce": "alice-reject-nonce-002"},
                    )
                    assert reject.status_code == 200, reject.text
                    assert reject.json()["status"] == "rejected"

                    chat_events2 = await chat_task2
                    done2 = next(d for e, d in chat_events2 if e == "done")
                    rejected_ev = await collector_a.wait_for(
                        lambda ev: ev[0] == "notification"
                        and ev[1].get("notification_type") == "approval_rejected"
                        and ev[1].get("metadata", {}).get("approval_id") == approval_id2,
                        description="approval rejected notification",
                    )
                    assert rejected_ev[1]["category"] == "approval"
                    assert rejected_ev[1]["metadata"]["status"] == "rejected"
                    audits2 = await app.state.db.list_tool_audit(done2["task_run_id"])
                    assert audits2[0]["approval_status"] == "rejected"
                    assert (
                        settings.workspace_root / "secure.txt"
                    ).read_text(encoding="utf-8") == "approved content"

                    # Unauthenticated access is rejected everywhere.
                    assert (
                        await client.get("/api/v1/notifications")
                    ).status_code == 401
                    assert (
                        await client.get("/api/v1/notifications/events")
                    ).status_code == 401
                    assert (
                        await client.get(
                            "/api/v1/notifications/preferences"
                        )
                    ).status_code == 401
                    assert (
                        await client.post(
                            f"/api/v1/approvals/{approval_id2}",
                            json={"decision": "approve"},
                        )
                    ).status_code == 401
                    assert (
                        await client.get("/api/v1/approvals/pending")
                    ).status_code == 401
                finally:
                    await collector_a.stop()
                    await collector_b.stop()


async def test_approval_expiry_reminder_expired_decision_and_dedupe(
    tmp_path: Path,
) -> None:
    async def write_fn(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="write_file",
                    json_args='{"path": "expired.txt", "content": "nope"}',
                )
            }
        else:
            yield "Expired without writing"

    app, settings = _build_notify_app(
        tmp_path,
        model_factory=lambda _m: FunctionModel(stream_function=write_fn),
        approval_timeout=0.9,
    )
    async with app.router.lifespan_context(app):
        async with _live_server(app) as base_url:
            async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
                token, _ = await _make_personal_token(client, "Expiry Tester")
                collector = SseCollector(base_url, token)
                await collector.start()
                try:
                    chat_task = asyncio.create_task(
                        _run_chat(client, token, "Write expired.txt")
                    )
                    pending = await _wait_until(
                        lambda: client.get(
                            "/api/v1/approvals/pending", headers=_auth(token)
                        ),
                        lambda r: r.status_code == 200 and len(r.json()["items"]) == 1,
                        description="pending approval",
                    )
                    approval = pending.json()["items"][0]
                    approval_id = str(approval["approval_id"])

                    reminder_ev = await collector.wait_for(
                        lambda ev: ev[0] == "notification"
                        and ev[1].get("notification_type") == "approval_expiring"
                        and ev[1].get("metadata", {}).get("approval_id") == approval_id,
                        timeout=5.0,
                        description="approval expiry reminder",
                    )
                    reminder = reminder_ev[1]
                    assert reminder["category"] == "approval"
                    assert reminder["metadata"]["actions"] == ["approve", "reject"]
                    assert "about to expire" in reminder["title"].lower()

                    # Re-scheduling the same reminder must not duplicate it.
                    app.state.notifications.schedule_approval_expiry_reminder(
                        approval_id=approval_id,
                        owner_id=approval["owner_id"],
                        session_id=approval["session_id"],
                        task_run_id=approval["task_run_id"],
                        tool_name=approval["tool_name"],
                        expires_at=approval["expires_at"],
                        delay_seconds=0.0,
                    )
                    await asyncio.sleep(0.25)
                    expiring_count = sum(
                        1
                        for i in (await _list(client, token, limit=100))["items"]
                        if i["notification_type"] == "approval_expiring"
                        and i["metadata"].get("approval_id") == approval_id
                    )
                    assert expiring_count == 1

                    # Wait past expiry then attempt a late decision => 409 Conflict.
                    await asyncio.sleep(1.0)
                    late = await client.post(
                        f"/api/v1/approvals/{approval_id}",
                        headers=_auth(token),
                        json={"decision": "approve", "nonce": "late-nonce"},
                    )
                    assert late.status_code == 409

                    chat_events = await chat_task
                    done = next(d for e, d in chat_events if e == "done")
                    assert done["status"] in {"failed", "completed"}
                    assert not (settings.workspace_root / "expired.txt").exists()

                    timeout_ev = await collector.wait_for(
                        lambda ev: ev[0] == "notification"
                        and ev[1].get("notification_type") == "approval_rejected"
                        and ev[1].get("metadata", {}).get("approval_id") == approval_id
                        and ev[1].get("metadata", {}).get("status") == "timeout",
                        timeout=5.0,
                        description="timeout rejection notification",
                    )
                    assert "expired" in timeout_ev[1]["title"].lower()
                    assert "expired" in timeout_ev[1]["message"].lower()
                finally:
                    await collector.stop()


async def test_multi_device_sync_offline_reconnect_read_delete_clear(
    tmp_path: Path,
) -> None:
    async def stream_fn(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        yield "Synced reply"

    app, _ = _build_notify_app(
        tmp_path, model_factory=lambda _m: FunctionModel(stream_function=stream_fn)
    )
    async with app.router.lifespan_context(app):
        async with _live_server(app) as base_url:
            async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
                dev1 = SseCollector(base_url, TEST_TOKEN)
                dev2 = SseCollector(base_url, TEST_TOKEN)
                await dev1.start()
                await dev2.start()
                dev3: SseCollector | None = None
                dev4: SseCollector | None = None
                try:
                    # Both devices receive the same notification exactly once.
                    chat_events = await _run_chat(client, TEST_TOKEN, "Say hello")
                    done = next(d for e, d in chat_events if e == "done")
                    ev1 = await dev1.wait_for(
                        lambda ev: ev[0] == "notification"
                        and ev[1].get("related_task_id") == done["task_run_id"],
                        description="device 1 notification",
                    )
                    ev2 = await dev2.wait_for(
                        lambda ev: ev[0] == "notification"
                        and ev[1].get("related_task_id") == done["task_run_id"],
                        description="device 2 notification",
                    )
                    assert ev1[1]["id"] == ev2[1]["id"]
                    notif_id = ev1[1]["id"]
                    await asyncio.sleep(0.15)
                    assert dev1.count(lambda ev: ev[0] == "notification") == 1
                    assert dev2.count(lambda ev: ev[0] == "notification") == 1

                    # Read state on device 1 syncs live to device 2 + unread counters.
                    read_resp = await client.post(
                        f"/api/v1/notifications/{notif_id}/read",
                        headers=MASTER_HEADERS,
                        json={"is_read": True},
                    )
                    assert read_resp.status_code == 200
                    assert read_resp.json()["is_read"] is True
                    for coll in (dev1, dev2):
                        updated = await coll.wait_for(
                            lambda ev: ev[0] == "notification_updated"
                            and ev[1].get("id") == notif_id,
                            description="read sync event",
                        )
                        assert updated[1]["is_read"] is True
                        assert updated[1]["unread_count"] == 0
                        assert updated[1]["read_at"]
                    assert (
                        await client.get(
                            "/api/v1/notifications/unread-count",
                            headers=MASTER_HEADERS,
                        )
                    ).json()["unread_count"] == 0

                    # Both devices go offline; new notifications persist without loss.
                    await dev1.stop()
                    await dev2.stop()
                    await asyncio.sleep(0.05)
                    offline_fail = await app.state.notifications.notify_task_failed(
                        owner_id="local-owner",
                        session_id=done["session_id"],
                        task_run_id="offline-task-1",
                        summary="Offline background failure",
                        error="boom",
                    )
                    offline_done = await app.state.notifications.notify_task_completed(
                        owner_id="local-owner",
                        session_id=done["session_id"],
                        task_run_id="offline-task-2",
                        title="Offline output ready",
                        summary="Report generated while devices were offline",
                    )
                    assert offline_fail is not None and offline_done is not None
                    listing = await _list(client, TEST_TOKEN, filter="unread")
                    assert listing["unread_count"] == 2
                    assert {i["id"] for i in listing["items"]} == {
                        offline_fail["id"],
                        offline_done["id"],
                    }

                    # Reconnect devices: authoritative unread count in connected event,
                    # history resync via REST, and NO live replay of old events.
                    dev3 = SseCollector(base_url, TEST_TOKEN)
                    await dev3.start()
                    connected3 = await dev3.wait_for(lambda ev: ev[0] == "connected")
                    assert connected3[1]["unread_count"] == 2
                    await asyncio.sleep(0.25)
                    assert dev3.count(lambda ev: ev[0] == "notification") == 0
                    resynced = await _list(client, TEST_TOKEN, filter="unread")
                    assert resynced["unread_count"] == 2
                    assert len(resynced["items"]) == 2

                    # Retrying creation of an offline notification is deduplicated:
                    # same row returned, no duplicate SSE notification or row.
                    dupe = await app.state.notifications.notify_task_completed(
                        owner_id="local-owner",
                        session_id=done["session_id"],
                        task_run_id="offline-task-2",
                        title="Offline output ready",
                        summary="duplicate digest",
                    )
                    assert dupe is not None and dupe["id"] == offline_done["id"]
                    await asyncio.sleep(0.2)
                    assert dev3.count(lambda ev: ev[0] == "notification") == 0
                    assert (await _list(client, TEST_TOKEN))["unread_count"] == 2

                    # Second reconnected device receives live mark-all-read + delete sync.
                    dev4 = SseCollector(base_url, TEST_TOKEN)
                    await dev4.start()
                    mark_all = await client.post(
                        "/api/v1/notifications/read-all", headers=MASTER_HEADERS
                    )
                    assert mark_all.status_code == 200
                    assert mark_all.json()["unread_count"] == 0
                    for coll in (dev3, dev4):
                        ev = await coll.wait_for(
                            lambda e: e[0] == "notifications_read_all",
                            description="mark all read sync",
                        )
                        assert ev[1]["unread_count"] == 0
                        assert ev[1]["updated"] == 2
                    assert (await _list(client, TEST_TOKEN, filter="unread"))["items"] == []
                    assert (
                        await _list(client, TEST_TOKEN, filter="all")
                    )["unread_count"] == 0

                    # New live notification with dedup key delivered exactly once to both.
                    live1 = await app.state.notifications.create_notification(
                        user_id="local-owner",
                        notification_type="task_completed",
                        title="Live dedup test",
                        message="only once",
                        dedup_key="manual-dedup-live-1",
                    )
                    await app.state.notifications.create_notification(
                        user_id="local-owner",
                        notification_type="task_completed",
                        title="Live dedup test",
                        message="only once",
                        dedup_key="manual-dedup-live-1",
                    )
                    assert live1 is not None
                    for coll in (dev3, dev4):
                        ev = await coll.wait_for(
                            lambda e: e[0] == "notification"
                            and e[1].get("id") == live1["id"],
                            description="live dedup notification",
                        )
                        assert ev[1]["title"] == "Live dedup test"
                    await asyncio.sleep(0.15)
                    assert (
                        dev3.count(
                            lambda e: e[0] == "notification"
                            and e[1].get("id") == live1["id"]
                        )
                        == 1
                    )

                    # Delete one notification syncs across devices.
                    first_offline_id = offline_fail["id"]
                    deleted = await client.delete(
                        f"/api/v1/notifications/{first_offline_id}",
                        headers=MASTER_HEADERS,
                    )
                    assert deleted.status_code == 200
                    for coll in (dev3, dev4):
                        ev = await coll.wait_for(
                            lambda e: e[0] == "notification_deleted"
                            and e[1].get("notification_id") == first_offline_id,
                            description="delete sync",
                        )
                        assert ev[1]["deleted"] is True

                    # Clear all notifications syncs across devices and empties history.
                    cleared = await client.delete(
                        "/api/v1/notifications", headers=MASTER_HEADERS
                    )
                    assert cleared.status_code == 200
                    assert cleared.json()["deleted"] >= 2
                    for coll in (dev3, dev4):
                        await coll.wait_for(
                            lambda e: e[0] == "notifications_cleared",
                            description="clear all sync",
                        )
                    empty = await _list(client, TEST_TOKEN)
                    assert empty["items"] == [] and empty["unread_count"] == 0
                finally:
                    await dev1.stop()
                    await dev2.stop()
                    if dev3 is not None:
                        await dev3.stop()
                    if dev4 is not None:
                        await dev4.stop()


async def test_multi_user_isolation_preferences_and_devices(tmp_path: Path) -> None:
    async def stream_fn(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        yield "Private response"

    app, _ = _build_notify_app(
        tmp_path, model_factory=lambda _m: FunctionModel(stream_function=stream_fn)
    )
    async with app.router.lifespan_context(app):
        async with _live_server(app) as base_url:
            async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
                token_a, user_a = await _make_personal_token(client, "User A")
                token_b, user_b = await _make_personal_token(client, "User B")
                coll_a = SseCollector(base_url, token_a)
                coll_b = SseCollector(base_url, token_b)
                await coll_a.start()
                await coll_b.start()
                try:
                    # Alice gets a real chat completion notification; Bob gets nothing.
                    await _run_chat(client, token_a, "Say hello as Alice")
                    notif_a_ev = await coll_a.wait_for(
                        lambda ev: ev[0] == "notification",
                        description="Alice notification",
                    )
                    item_a = notif_a_ev[1]
                    assert item_a["user_id"] == user_a
                    await asyncio.sleep(0.2)
                    assert coll_b.count(lambda ev: ev[0] == "notification") == 0

                    list_a = await _list(client, token_a)
                    list_b = await _list(client, token_b)
                    assert list_a["unread_count"] == 1
                    assert [i["id"] for i in list_a["items"]] == [item_a["id"]]
                    assert list_b["items"] == [] and list_b["unread_count"] == 0

                    # Bob cannot mark read, delete, or clear Alice's notifications.
                    assert (
                        await client.post(
                            f"/api/v1/notifications/{item_a['id']}/read",
                            headers=_auth(token_b),
                            json={"is_read": True},
                        )
                    ).status_code == 404
                    assert (
                        await client.delete(
                            f"/api/v1/notifications/{item_a['id']}",
                            headers=_auth(token_b),
                        )
                    ).status_code == 404
                    assert (
                        await _list(client, token_a)
                    )["items"][0]["is_read"] is False
                    # Bob's clear-all cannot affect Alice.
                    assert (
                        await client.delete("/api/v1/notifications", headers=_auth(token_b))
                    ).status_code == 200
                    assert len((await _list(client, token_a))["items"]) == 1

                    # Preferences are isolated per user and SSE sync only reaches that user.
                    patch_b = await client.patch(
                        "/api/v1/notifications/preferences",
                        headers=_auth(token_b),
                        json={
                            "chat_completion": False,
                            "sound_enabled": False,
                            "desktop_push": False,
                        },
                    )
                    assert patch_b.status_code == 200
                    pref_b = patch_b.json()
                    assert pref_b["chat_completion"] is False
                    assert pref_b["sound_enabled"] is False
                    await coll_b.wait_for(
                        lambda ev: ev[0] == "notification_preferences"
                        and ev[1].get("chat_completion") is False,
                        description="Bob preferences event",
                    )
                    await asyncio.sleep(0.15)
                    assert coll_a.count(lambda ev: ev[0] == "notification_preferences") == 0
                    prefs_a = await client.get(
                        "/api/v1/notifications/preferences", headers=_auth(token_a)
                    )
                    assert prefs_a.json()["chat_completion"] is True
                    assert prefs_a.json()["sound_enabled"] is True

                    # Devices bind strictly to the authenticated user; secrets stay hidden.
                    reg_a = await client.post(
                        "/api/v1/notifications/devices",
                        headers=_auth(token_a),
                        json={
                            "device_key": "alice-phone",
                            "device_name": "Alice Pixel",
                            "platform": "android",
                            "push_provider": "fcm",
                            "push_token": "secret-fcm-token-a",
                        },
                    )
                    assert reg_a.status_code == 200, reg_a.text
                    dev_a = reg_a.json()
                    assert dev_a["device_key"] == "alice-phone"
                    assert dev_a["has_push_token"] is True
                    assert "push_token" not in dev_a
                    assert "secret-fcm-token-a" not in reg_a.text

                    devices_b = await client.get(
                        "/api/v1/notifications/devices", headers=_auth(token_b)
                    )
                    assert devices_b.json()["devices"] == []
                    assert (
                        await client.delete(
                            f"/api/v1/notifications/devices/{dev_a['id']}",
                            headers=_auth(token_b),
                        )
                    ).status_code == 404
                    # Bob cannot delete Alice's device; Alice still sees it.
                    devices_a = await client.get(
                        "/api/v1/notifications/devices", headers=_auth(token_a)
                    )
                    assert [d["id"] for d in devices_a.json()["devices"]] == [dev_a["id"]]

                    # Master token (local-owner) is also isolated from personal users.
                    master_list = await _list(client, TEST_TOKEN)
                    assert master_list["items"] == []
                    reg_master = await client.post(
                        "/api/v1/notifications/devices",
                        headers=MASTER_HEADERS,
                        json={"device_key": "master-web", "platform": "web"},
                    )
                    assert reg_master.status_code == 200
                    assert (
                        await client.delete(
                            f"/api/v1/notifications/devices/{reg_master.json()['id']}",
                            headers=_auth(token_a),
                        )
                    ).status_code == 404

                    # Raw personal tokens are never written to the SQLite file.
                    raw_db = app.state.settings.db_path.read_bytes()
                    assert token_a.encode("utf-8") not in raw_db
                    assert token_b.encode("utf-8") not in raw_db
                finally:
                    await coll_a.stop()
                    await coll_b.stop()


async def test_external_push_devices_retry_bounds_and_pref_gating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LITEAGENT_VAPID_PRIVATE_KEY", raising=False)
    monkeypatch.delenv("LITEAGENT_FCM_SERVICE_ACCOUNT_JSON", raising=False)

    async def plain_fn(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        yield "Device fanout reply"

    app, _ = _build_notify_app(
        tmp_path, model_factory=lambda _m: FunctionModel(stream_function=plain_fn)
    )
    async with app.router.lifespan_context(app):
        async with _live_server(app) as base_url:
            async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
                token, user_id = await _make_personal_token(client, "Push Tester")

                def _register(device_key: str, platform: str, **extra: Any) -> Any:
                    payload: dict[str, Any] = {
                        "device_key": device_key,
                        "device_name": f"{platform}-{device_key}",
                        "platform": platform,
                        **extra,
                    }
                    return client.post(
                        "/api/v1/notifications/devices",
                        headers=_auth(token),
                        json=payload,
                    )

                web_incomplete = await _register("web-incomplete", "web")
                web_complete = await _register(
                    "web-complete",
                    "web",
                    push_provider="webpush",
                    push_endpoint="https://updates.push.example.invalid/wpush/v2/fake",
                    push_auth="fake-auth-secret",
                    push_p256dh="fake-p256dh-public",
                )
                android = await _register(
                    "android-1",
                    "android",
                    push_provider="fcm",
                    push_token="fake-fcm-token",
                )
                ios = await _register(
                    "ios-1",
                    "ios",
                    push_provider="apns",
                    push_token="fake-apns-token",
                )
                windows = await _register("desktop-win", "windows")
                disabled = await _register(
                    "desktop-disabled", "windows", enabled=False
                )
                for resp in (
                    web_incomplete,
                    web_complete,
                    android,
                    ios,
                    windows,
                    disabled,
                ):
                    assert resp.status_code == 200, resp.text
                    assert "push_token" not in resp.json()
                    assert "push_endpoint" not in resp.json()
                    assert "push_auth" not in resp.json()
                    assert "push_p256dh" not in resp.json()
                device_ids = {
                    "web_incomplete": web_incomplete.json()["id"],
                    "web_complete": web_complete.json()["id"],
                    "android": android.json()["id"],
                    "ios": ios.json()["id"],
                    "windows": windows.json()["id"],
                    "disabled": disabled.json()["id"],
                }
                listed = await client.get(
                    "/api/v1/notifications/devices", headers=_auth(token)
                )
                assert len(listed.json()["devices"]) == 6
                assert web_complete.json()["has_web_subscription"] is True
                assert web_incomplete.json()["has_web_subscription"] is False
                assert "fake-auth-secret" not in listed.text

                # Device connected => desktop channel is considered online.
                collector = SseCollector(base_url, token)
                await collector.start()
                try:
                    async with httpx.AsyncClient(base_url=base_url) as api_client:
                        await _run_chat(api_client, token, "Say hello to devices")
                    notif_list = await _wait_until(
                        lambda: _list(client, token),
                        lambda res: any(
                            i["notification_type"] == "chat_completed"
                            for i in res["items"]
                        ),
                        description="fanout notification",
                    )
                    notif_id = next(
                        i["id"]
                        for i in notif_list["items"]
                        if i["notification_type"] == "chat_completed"
                    )
                    await app.state.notifications.drain_deliveries()
                    deliveries = await _wait_until(
                        lambda: app.state.db.list_notification_deliveries(
                            user_id=user_id, limit=100
                        ),
                        lambda rows: len(
                            [d for d in rows if d["notification_id"] == notif_id]
                        )
                        >= 6,
                        description="fanout delivery records",
                    )
                    rows = [d for d in deliveries if d["notification_id"] == notif_id]
                    by_channel: dict[str, list[dict[str, Any]]] = {}
                    for row in rows:
                        by_channel.setdefault(str(row["channel"]), []).append(row)

                    assert by_channel["in_app"][0]["status"] == "sent"
                    # Disabled device never receives external delivery rows.
                    assert all(
                        d["device_id"] != device_ids["disabled"] for d in rows
                    )
                    # Desktop online device: delivered via SSE presence.
                    desktop = [
                        d
                        for d in by_channel["desktop"]
                        if d["device_id"] == device_ids["windows"]
                    ]
                    assert len(desktop) == 1
                    assert desktop[0]["status"] == "sent"
                    # Incomplete web subscription skipped; complete subscription fails
                    # because pywebpush/VAPID are not configured in this environment.
                    web_rows = {
                        d["device_id"]: d for d in by_channel["web_push"]
                    }
                    assert web_rows[device_ids["web_incomplete"]]["status"] == "skipped"
                    assert (
                        web_rows[device_ids["web_incomplete"]]["last_error"]
                        == "web_push_subscription_incomplete"
                    )
                    web_complete_row = web_rows[device_ids["web_complete"]]
                    assert web_complete_row["status"] == "failed"
                    assert web_complete_row["last_error"] in {
                        "pywebpush_not_installed_or_vapid_missing",
                        "vapid_private_key_not_configured",
                    } or web_complete_row["last_error"].startswith("web_push_failed")
                    # Mobile push attempts use real FCM path; missing credentials recorded.
                    mobile_rows = {
                        d["device_id"]: d for d in by_channel["mobile_push"]
                    }
                    for device_key in ("android", "ios"):
                        row = mobile_rows[device_ids[device_key]]
                        assert row["status"] == "failed"
                        assert row["last_error"] in {
                            "fcm_credentials_not_configured",
                            "google_auth_not_installed",
                        } or row["last_error"].startswith("fcm_")
                        assert row["attempts"] == 1

                    # Retry caller's failed deliveries with bounded attempts (max 3).
                    retry1 = await client.post(
                        "/api/v1/notifications/deliveries/retry",
                        headers=_auth(token),
                    )
                    assert retry1.status_code == 200
                    r1 = retry1.json()
                    assert r1["processed"] >= 2
                    assert r1["failed"] >= 2
                    retry2 = await client.post(
                        "/api/v1/notifications/deliveries/retry",
                        headers=_auth(token),
                    )
                    assert retry2.status_code == 200
                    assert retry2.json()["failed"] >= 2
                    # Third sweep hits max_delivery_attempts=3 and stops retrying.
                    retry3 = await client.post(
                        "/api/v1/notifications/deliveries/retry",
                        headers=_auth(token),
                    )
                    assert retry3.status_code == 200
                    assert retry3.json()["processed"] == 0
                    final_deliveries = await app.state.db.list_notification_deliveries(
                        user_id=user_id, limit=100
                    )
                    failed_rows = [
                        d
                        for d in final_deliveries
                        if d["channel"] in {"web_push", "mobile_push"}
                        and d["device_id"]
                        in {device_ids["web_complete"], device_ids["android"], device_ids["ios"]}
                    ]
                    assert all(d["attempts"] == 3 for d in failed_rows)
                    assert all(d["status"] == "failed" for d in failed_rows)

                    # A different user's retry sweeps nothing belonging to this user.
                    other_token, _ = await _make_personal_token(client, "Other")
                    other_retry = await client.post(
                        "/api/v1/notifications/deliveries/retry",
                        headers=_auth(other_token),
                    )
                    assert other_retry.status_code == 200
                    assert other_retry.json()["processed"] == 0

                    # Offline desktop device: recorded skipped and replayed on reconnect.
                    await collector.stop()
                    await asyncio.sleep(0.05)
                    offline_done = await app.state.notifications.notify_task_completed(
                        owner_id=user_id,
                        task_run_id="tr-desktop-offline",
                        title="Offline desktop output",
                        summary="ready",
                    )
                    assert offline_done is not None
                    await app.state.notifications.drain_deliveries()
                    offline_rows = await app.state.db.list_notification_deliveries(
                        user_id=user_id, limit=100
                    )
                    desktop_offline = next(
                        d
                        for d in offline_rows
                        if d["notification_id"] == offline_done["id"]
                        and d["channel"] == "desktop"
                    )
                    assert desktop_offline["status"] == "skipped"
                    assert (
                        desktop_offline["last_error"]
                        == "device_offline_replay_on_reconnect"
                    )

                    # Channel preference gating: disabled browser/mobile pushes are not attempted.
                    patch = await client.patch(
                        "/api/v1/notifications/preferences",
                        headers=_auth(token),
                        json={"browser_push": False, "mobile_push": False},
                    )
                    assert patch.status_code == 200
                    gated = await app.state.notifications.notify_task_completed(
                        owner_id=user_id,
                        task_run_id="tr-gated",
                        title="Gated channels",
                        summary="no browser/mobile push",
                    )
                    assert gated is not None
                    await app.state.notifications.drain_deliveries()
                    gated_rows = [
                        d
                        for d in await app.state.db.list_notification_deliveries(
                            user_id=user_id, limit=100
                        )
                        if d["notification_id"] == gated["id"]
                    ]
                    assert {d["channel"] for d in gated_rows} == {"in_app", "desktop"}

                    # All channel preferences off => only in_app delivery is recorded.
                    patch2 = await client.patch(
                        "/api/v1/notifications/preferences",
                        headers=_auth(token),
                        json={"desktop_push": False},
                    )
                    assert patch2.status_code == 200
                    all_off = await app.state.notifications.notify_task_completed(
                        owner_id=user_id,
                        task_run_id="tr-all-off",
                        title="In-app only",
                        summary="silent",
                    )
                    assert all_off is not None
                    await app.state.notifications.drain_deliveries()
                    all_off_rows = [
                        d
                        for d in await app.state.db.list_notification_deliveries(
                            user_id=user_id, limit=100
                        )
                        if d["notification_id"] == all_off["id"]
                    ]
                    assert [d["channel"] for d in all_off_rows] == ["in_app"]
                finally:
                    await collector.stop()


async def test_desktop_bridge_live_sse_native_dispatch_and_catchup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Real Windows toast + winsound chime are attempted by DesktopNotifier.
    async def plain_fn(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        yield "Desktop bridge chat reply"

    app, _ = _build_notify_app(
        tmp_path, model_factory=lambda _m: FunctionModel(stream_function=plain_fn)
    )
    async with app.router.lifespan_context(app):
        async with _live_server(app) as base_url:
            async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
                token, user_id = await _make_personal_token(client, "Desktop Tester")
                notifier = DesktopNotifier()
                alerts: list[NotificationPayload] = []
                bridge = DesktopNotificationBridge(
                    hub_url=base_url,
                    token=token,
                    notifier=notifier,
                    on_alert=lambda p: alerts.append(p),
                    poll_retry_delays=(0.1, 0.4),
                )
                stop = asyncio.Event()
                task = asyncio.create_task(bridge.run_forever(stop))
                try:
                    # Wait for live SSE connection (connected event => _connected_once).
                    await _wait_until(
                        lambda: asyncio.sleep(0, result=bridge._connected_once),
                        bool,
                        timeout=6.0,
                        description="desktop bridge SSE connection",
                    )
                    # Trigger a real chat completion notification via live API.
                    chat_events = await _run_chat(client, token, "Say hello desktop")
                    done = next(d for e, d in chat_events if e == "done")
                    await _wait_until(
                        lambda: asyncio.sleep(0, result=len(alerts)),
                        lambda n: n >= 1,
                        timeout=8.0,
                        description="desktop native alert",
                    )
                    assert bridge.alerts_emitted == 1
                    assert alerts[0].id
                    assert alerts[0].related_task_id == done["task_run_id"]
                    assert alerts[0].title == "Response ready"
                    assert "Desktop bridge chat reply" in alerts[0].message
                    assert notifier.last_dispatch.get("kind") == "toast"
                    if platform.system().lower() == "windows":
                        assert notifier.last_dispatch.get("ok") is True

                    # Replaying the same notification must not cause a duplicate alert.
                    await app.state.notifications.notify_chat_completed(
                        owner_id=user_id,
                        session_id=str(done["session_id"]),
                        task_run_id=str(done["task_run_id"]),
                        preview="duplicate",
                    )
                    await asyncio.sleep(0.25)
                    assert bridge.alerts_emitted == 1 and len(alerts) == 1

                    # Preference sync over SSE gates desktop alerts.
                    patch = await client.patch(
                        "/api/v1/notifications/preferences",
                        headers=_auth(token),
                        json={"desktop_push": False},
                    )
                    assert patch.status_code == 200
                    await _wait_until(
                        lambda: asyncio.sleep(0, result=bridge.prefs.get("desktop_push")),
                        lambda v: v is False,
                        description="bridge preference sync",
                    )
                    gated = await app.state.notifications.notify_task_completed(
                        owner_id=user_id,
                        task_run_id="desktop-gated-task",
                        title="Gated desktop task",
                        summary="must stay silent",
                    )
                    assert gated is not None
                    await _wait_until(
                        lambda: asyncio.sleep(0, result=gated["id"] in bridge.seen_ids),
                        bool,
                        timeout=5.0,
                        description="bridge observed gated event",
                    )
                    assert gated["id"] not in bridge.alerted_ids
                    assert bridge.alerts_emitted == 1

                    # Re-enable desktop alerts, stop bridge (offline), create two notifications,
                    # then reconnect: missed unread notifications catch up exactly once.
                    await client.patch(
                        "/api/v1/notifications/preferences",
                        headers=_auth(token),
                        json={"desktop_push": True},
                    )
                    # Mark existing notifications read so reconnect catch-up only
                    # replays the notifications missed while the bridge was offline.
                    mark_all = await client.post(
                        "/api/v1/notifications/read-all", headers=_auth(token)
                    )
                    assert mark_all.status_code == 200
                    assert mark_all.json()["unread_count"] == 0
                    stop.set()
                    await asyncio.wait_for(task, timeout=5.0)
                    await asyncio.sleep(0.1)

                    missed1 = await app.state.notifications.notify_task_completed(
                        owner_id=user_id,
                        task_run_id="missed-task-1",
                        title="Missed while offline",
                        summary="first",
                    )
                    missed2 = await app.state.notifications.notify_task_failed(
                        owner_id=user_id,
                        task_run_id="missed-task-2",
                        summary="second",
                        error="offline failure",
                    )
                    assert missed1 is not None and missed2 is not None

                    bridge2 = DesktopNotificationBridge(
                        hub_url=base_url,
                        token=token,
                        notifier=notifier,
                        on_alert=lambda p: alerts.append(p),
                        poll_retry_delays=(0.1, 0.4),
                    )
                    stop2 = asyncio.Event()
                    task2 = asyncio.create_task(bridge2.run_forever(stop2))
                    try:
                        await _wait_until(
                            lambda: asyncio.sleep(0, result=len(alerts)),
                            lambda n: n >= 3,
                            timeout=8.0,
                            description="offline catch-up desktop alerts",
                        )
                        assert bridge2.alerts_emitted == 2
                        caught_ids = {p.id for p in alerts[1:]}
                        assert {missed1["id"], missed2["id"]}.issubset(caught_ids)
                        # Reconnect dedup: explicit live replay of caught notification stays silent.
                        await bridge2.handle_event("notification", missed1)
                        assert bridge2.alerts_emitted == 2
                        assert len(alerts) == 3
                    finally:
                        stop2.set()
                        await asyncio.wait_for(task2, timeout=5.0)
                finally:
                    stop.set()
                    if not task.done():
                        task.cancel()
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            await task

                # Wrong token => bridge stops cleanly with 401 and never alerts.
                bad = DesktopNotificationBridge(
                    hub_url=base_url,
                    token="invalid-token-value",
                    notifier=notifier,
                )
                await asyncio.wait_for(bad.run_forever(asyncio.Event()), timeout=5.0)
                assert bad.alerts_emitted == 0
                assert bad.last_event_error and "401" in bad.last_event_error


@pytest.mark.skipif(
    not (REPO_ROOT / "scripts" / "desktop_wakeword.py").exists(),
    reason="desktop wakeword script missing",
)
async def test_desktop_bridge_module_cli_starts_against_live_hub(tmp_path: Path) -> None:
    """Smoke-test the real `python -m liteagent.desktop.notifications` CLI subprocess."""
    app, _ = _build_notify_app(tmp_path, model_factory=None)
    async with app.router.lifespan_context(app):
        async with _live_server(app) as base_url:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "liteagent.desktop.notifications",
                "--hub-url",
                base_url,
                "--token",
                TEST_TOKEN,
                "--notifications-only",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=str(REPO_ROOT),
            )
            try:
                assert proc.stdout is not None
                first_line = await asyncio.wait_for(proc.stdout.readline(), timeout=10.0)
                text = first_line.decode("utf-8", errors="replace")
                assert "Listening on" in text
                assert "/api/v1/notifications/events" in text
                # Push a live notification and confirm the CLI handles it (prints alert).
                await app.state.notifications.notify_task_completed(
                    owner_id="local-owner",
                    task_run_id="cli-smoke-task",
                    title="CLI smoke notification",
                    summary="delivered to subprocess bridge",
                )
                lines = [text]
                loop = asyncio.get_running_loop()
                deadline = loop.time() + 8.0
                while loop.time() < deadline and not any(
                    "[notification]" in ln for ln in lines
                ):
                    remaining = max(0.1, deadline - loop.time())
                    chunk = await asyncio.wait_for(
                        proc.stdout.readline(), timeout=remaining
                    )
                    if not chunk:
                        break
                    lines.append(chunk.decode("utf-8", errors="replace"))
                joined = "".join(lines)
                assert "[notification] CLI smoke notification" in joined
            finally:
                if proc.returncode is None:
                    proc.terminate()
                    with contextlib.suppress(TimeoutError, ProcessLookupError):
                        await asyncio.wait_for(proc.wait(), timeout=5.0)
                    if proc.returncode is None:
                        proc.kill()
                        await proc.wait()

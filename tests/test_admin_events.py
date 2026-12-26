"""Tests for live AdminEventBus pub/sub, coalescing, and SSE auth protection."""

from __future__ import annotations

import asyncio

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from liteagent.admin_events import AdminEventBus
from liteagent.api import admin as admin_api
from liteagent.config import Settings, get_settings


async def test_admin_event_bus_multiclient_coalescing_and_cleanup() -> None:
    bus = AdminEventBus()
    sub1 = bus.subscribe(keepalive_seconds=None)
    sub2 = bus.subscribe(keepalive_seconds=None)

    # First event on both is "connected"
    c1 = await anext(sub1)
    c2 = await anext(sub2)
    assert c1.event == "connected"
    assert c2.event == "connected"
    assert bus.subscriber_count() == 2

    # Broadcast reaches both subscribers simultaneously
    bus.publish("model_changed", {"action": "create", "model_id": "m1"})
    e1 = await asyncio.wait_for(anext(sub1), timeout=1.0)
    e2 = await asyncio.wait_for(anext(sub2), timeout=1.0)
    assert e1.event == "model_changed"
    assert e2.event == "model_changed"

    # Debounced/coalesced event suppresses rapid duplicates
    bus.publish("metrics_updated", {"n": 1}, min_interval_seconds=10.0)
    bus.publish("metrics_updated", {"n": 2}, min_interval_seconds=10.0)
    m1 = await asyncio.wait_for(anext(sub1), timeout=1.0)
    assert m1.event == "metrics_updated"
    assert m1.data == {"n": 1}

    # Closing streams cleans up subscriber queues (zero memory leak)
    await sub1.aclose()
    await sub2.aclose()
    assert bus.subscriber_count() == 0


async def test_admin_events_endpoint_requires_admin_auth(tmp_path) -> None:
    settings = Settings(
        api_token="m" * 32,
        db_path=tmp_path / "adm.db",
        workspace_root=tmp_path / "ws",
    )
    settings.workspace_root.mkdir(parents=True, exist_ok=True)
    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings
    app.include_router(admin_api.router)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.get("/api/v1/admin/events")
        assert r.status_code == 401

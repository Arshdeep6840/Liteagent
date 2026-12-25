"""Two-stage model router unit tests."""

from __future__ import annotations

import asyncio

from liteagent.agent.router import ModelRouter
from liteagent.config import Settings


async def test_router_heuristics_classifier_and_fallback() -> None:
    settings = Settings(
        api_token="a" * 32,
        fast_model="qwen3:4b",
        model="qwen3:8b",
        routing_enabled=True,
        router_timeout_seconds=0.2,
    )
    router = ModelRouter(settings)
    try:
        # Heuristic -> heavy
        h = await router.route("Analyze this Python file")
        assert h.model == "qwen3:8b"
        assert h.stage == "heuristic"

        # Classifier -> fast
        async def _fast(_p: str) -> str:
            return '{"route": "fast", "confidence": 0.9}'

        router._classify_with_fast_model = _fast  # type: ignore[method-assign]
        f = await router.route("What is 2 + 2?")
        assert f.model == "qwen3:4b"
        assert f.stage == "classifier"

        # Timeout -> fallback heavy
        async def _slow(_p: str) -> str:
            await asyncio.sleep(1.0)
            return '{"route": "fast", "confidence": 1.0}'

        router._classify_with_fast_model = _slow  # type: ignore[method-assign]
        fb = await router.route("Hi")
        assert fb.model == "qwen3:8b"
        assert fb.stage == "fallback"

        # ROUTING_ENABLED=false -> heavy
        settings.routing_enabled = False
        dis = await router.route("Hi")
        assert dis.model == "qwen3:8b"
        assert dis.stage == "routing_disabled"
    finally:
        await router.close()

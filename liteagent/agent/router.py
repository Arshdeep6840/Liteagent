"""Two-stage model router (heuristics + 2s fast-model JSON classifier)."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

from liteagent.config import Settings

_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)


class RouteOutput(BaseModel):
    """Strict JSON schema for Stage 2 fast-model route classification."""

    route: Literal["fast", "heavy"]
    reason: str = ""
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


@dataclass(slots=True)
class RouteDecision:
    """Resolved model selection and routing stage."""

    model: str
    route: Literal["fast", "heavy", "override"]
    stage: str


class ModelRouter:
    """Routes simple Q&A to fast_model and complex/tool tasks to heavy model."""

    _HEAVY_KEYWORDS: tuple[str, ...] = (
        "analyze",
        "code",
        "compare",
        "create",
        "debug",
        "delete",
        "edit",
        "execute",
        "file",
        "implement",
        "notes",
        "plan",
        "refactor",
        "research",
        "run",
        "search",
        "step",
        "tool",
        "write",
    )

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client = httpx.AsyncClient(
            base_url=settings.llm_base_url.rstrip("/"),
            headers={"Authorization": "Bearer local-unused"},
            timeout=settings.router_timeout_seconds,
        )

    async def close(self) -> None:
        """Close HTTP client pool."""
        await self._client.aclose()

    async def _classify_with_fast_model(self, prompt: str) -> str:
        resp = await self._client.post(
            "/chat/completions",
            json={
                "model": self.settings.fast_model,
                "temperature": 0.0,
                "max_tokens": 48,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            'Classify prompt complexity as JSON ONLY: '
                            '{"route": "fast" | "heavy", "reason": "<short reason>"}.'
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
            },
        )
        resp.raise_for_status()
        choices = resp.json().get("choices") or []
        return str((choices[0].get("message") or {}).get("content") or "{}") if choices else "{}"

    async def route(
        self,
        prompt: str,
        *,
        model_override: str | None = None,
        has_attachments: bool = False,
    ) -> RouteDecision:
        """Select fast vs. heavy model gated by ROUTING_ENABLED."""
        if model_override:
            return RouteDecision(model=model_override, route="override", stage="override")

        if not self.settings.routing_enabled:
            return RouteDecision(
                model=self.settings.resolved_heavy_model,
                route="heavy",
                stage="routing_disabled",
            )

        lowered = prompt.lower()
        if (
            has_attachments
            or len(prompt) > 350
            or any(kw in lowered for kw in self._HEAVY_KEYWORDS)
        ):
            return RouteDecision(
                model=self.settings.resolved_heavy_model,
                route="heavy",
                stage="heuristic",
            )

        try:
            async with asyncio.timeout(self.settings.router_timeout_seconds):
                raw = await self._classify_with_fast_model(prompt)
            match = _JSON_OBJ_RE.search(raw)
            parsed = RouteOutput.model_validate(json.loads(match.group(0) if match else raw))
            if parsed.route == "fast" and parsed.confidence >= 0.6:
                return RouteDecision(
                    model=self.settings.fast_model,
                    route="fast",
                    stage="classifier",
                )
            return RouteDecision(
                model=self.settings.resolved_heavy_model,
                route="heavy",
                stage="classifier",
            )
        except (TimeoutError, ValidationError, json.JSONDecodeError, Exception):
            return RouteDecision(
                model=self.settings.resolved_heavy_model,
                route="heavy",
                stage="fallback",
            )

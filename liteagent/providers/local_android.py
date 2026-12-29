"""Adapter describing the lightweight on-device Android provider (Qwen3-1.7B Q4).

The model runs inside the Flutter/llama.cpp client (never on the Hub), so Hub-side
delegation/selection code treats it as an offline-capable provider that can be driven
through an optional OpenAI-compatible loopback endpoint exposed by the device bridge.
When no endpoint is supplied the provider reports itself unreachable so callers fall
back to the Hub/desktop Ollama provider instead of fabricating results.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from liteagent.providers.base import (
    AIProvider,
    ChatMessage,
    ProviderCapabilities,
    ProviderHealth,
)


class LocalAndroidProvider(AIProvider):
    """Offline quantized Android provider metadata + optional OpenAI-compatible bridge."""

    def __init__(
        self,
        *,
        provider_id: str = "android-local",
        model_name: str = "qwen3-1.7b-instruct-q4_k_m",
        endpoint_url: str | None = None,
        context_window: int = 4096,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.provider_id = provider_id
        self.kind = "local_android"
        self.model_name = model_name
        self.endpoint_url = endpoint_url.rstrip("/") if endpoint_url else None
        self.context_window = context_window
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=120.0)

    def capabilities(self, model_name: str | None = None) -> ProviderCapabilities:
        return ProviderCapabilities(
            chat=True,
            streaming=True,
            tools=True,
            vision=False,
            embeddings=False,
            offline=True,
            max_context_tokens=self.context_window,
            model_family="qwen3",
            quantized=True,
        )

    async def health(self) -> ProviderHealth:
        if not self.endpoint_url:
            return ProviderHealth(
                provider_id=self.provider_id,
                kind=self.kind,
                reachable=False,
                detail="on-device provider runs on the Android client (no Hub endpoint)",
                models=[],
            )
        try:
            resp = await self._client.get(f"{self.endpoint_url}/models", timeout=2.0)
            if resp.status_code >= 400:
                return ProviderHealth(
                    provider_id=self.provider_id,
                    kind=self.kind,
                    reachable=False,
                    detail=f"HTTP {resp.status_code}",
                    models=[],
                )
            return ProviderHealth(
                provider_id=self.provider_id,
                kind=self.kind,
                reachable=True,
                models=[self.model_name],
            )
        except (httpx.HTTPError, OSError, ValueError) as exc:
            return ProviderHealth(
                provider_id=self.provider_id,
                kind=self.kind,
                reachable=False,
                detail=str(exc)[:200],
                models=[],
            )

    async def list_models(self) -> list[str]:
        return [self.model_name]

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        *,
        model_name: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        if not self.endpoint_url:
            raise RuntimeError(
                "LocalAndroidProvider has no bridge endpoint; execute on device or delegate to Hub."
            )
        payload: dict[str, Any] = {
            "model": model_name or self.model_name,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "stream": True,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        async with self._client.stream(
            "POST", f"{self.endpoint_url}/chat/completions", json=payload
        ) as resp:
            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", errors="replace")
                raise RuntimeError(f"Android local chat failed ({resp.status_code}): {body[:200]}")
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                choices = chunk.get("choices") or []
                if choices:
                    content = (choices[0].get("delta") or {}).get("content")
                    if content:
                        yield str(content)

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

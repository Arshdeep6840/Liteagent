"""Ollama / OpenAI-compatible local provider adapter (desktop/PC Hub)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider as PydanticOpenAIProvider

from liteagent.providers.base import (
    AIProvider,
    ChatMessage,
    ProviderCapabilities,
    ProviderHealth,
)


class OllamaProvider(AIProvider):
    """Local Ollama/llama-server provider preserving the existing OpenAI-compatible setup."""

    def __init__(
        self,
        *,
        provider_id: str = "ollama-local",
        base_url: str = "http://127.0.0.1:11434/v1",
        api_key: str | None = None,
        default_model: str = "qwen3:8b",
        embed_model: str = "nomic-embed-text",
        context_window: int = 32_768,
        disable_thinking: bool = True,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.provider_id = provider_id
        self.kind = "ollama"
        self.base_url = base_url.rstrip("/")
        self.api_key = (api_key or "").strip() or "local-unused"
        self.default_model = default_model
        self.embed_model = embed_model
        self.context_window = context_window
        self.disable_thinking = disable_thinking
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=120.0)
        self._pydantic_provider: PydanticOpenAIProvider | None = None
        self._models: dict[str, OpenAIChatModel] = {}

    @property
    def api_root(self) -> str:
        """Return Ollama native API root (strip the /v1 OpenAI suffix)."""
        return self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url

    def capabilities(self, model_name: str | None = None) -> ProviderCapabilities:
        model = (model_name or self.default_model).lower()
        vision = any(tag in model for tag in ("vl", "vision", "llava"))
        embed = "embed" in model
        return ProviderCapabilities(
            chat=not embed,
            streaming=not embed,
            tools=not embed,
            vision=vision,
            embeddings=embed,
            offline=False,
            max_context_tokens=self.context_window,
            model_family=model.split(":")[0].split("-")[0],
            quantized=":" in model or "q4" in model or "q8" in model,
        )

    def _auth_headers(self) -> dict[str, str]:
        if self.api_key and self.api_key != "local-unused":
            return {"Authorization": f"Bearer {self.api_key}"}
        return {}

    async def health(self) -> ProviderHealth:
        try:
            resp = await self._client.get(
                f"{self.base_url}/models",
                headers=self._auth_headers(),
                timeout=1.8,
            )
            if resp.status_code >= 400:
                return ProviderHealth(
                    provider_id=self.provider_id,
                    kind=self.kind,
                    reachable=False,
                    detail=f"HTTP {resp.status_code}",
                )
            payload = resp.json()
            models = [
                str(item.get("id"))
                for item in (payload.get("data") or [])
                if isinstance(item, dict) and item.get("id")
            ]
            return ProviderHealth(
                provider_id=self.provider_id,
                kind=self.kind,
                reachable=True,
                models=models,
            )
        except (httpx.HTTPError, OSError, ValueError) as exc:
            return ProviderHealth(
                provider_id=self.provider_id,
                kind=self.kind,
                reachable=False,
                detail=str(exc)[:200],
            )

    async def list_models(self) -> list[str]:
        health = await self.health()
        return health.models

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        *,
        model_name: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        model = model_name or self.default_model
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "stream": True,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if self.disable_thinking and "qwen3" in model.lower():
            payload["think"] = False
        url = f"{self.base_url}/chat/completions"
        async with self._client.stream(
            "POST",
            url,
            json=payload,
            headers=self._auth_headers(),
        ) as resp:
            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", errors="replace")
                raise RuntimeError(f"Ollama chat failed ({resp.status_code}): {body[:300]}")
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
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                content = delta.get("content")
                if content:
                    yield str(content)

    async def embed(self, texts: list[str], *, model_name: str | None = None) -> list[list[float]]:
        model = model_name or self.embed_model
        resp = await self._client.post(
            f"{self.api_root}/api/embed",
            json={"model": model, "input": texts},
            headers=self._auth_headers(),
            timeout=60.0,
        )
        resp.raise_for_status()
        payload = resp.json()
        vectors = payload.get("embeddings")
        if not isinstance(vectors, list):
            raise RuntimeError("Ollama /api/embed returned no embeddings.")
        return [[float(x) for x in vec] for vec in vectors]

    def build_chat_model(self, model_name: str) -> Any | None:
        cached = self._models.get(model_name)
        if cached is not None:
            return cached
        if self._pydantic_provider is None:
            self._pydantic_provider = PydanticOpenAIProvider(
                base_url=self.base_url,
                api_key=self.api_key,
            )
        model = OpenAIChatModel(model_name=model_name, provider=self._pydantic_provider)
        self._models[model_name] = model
        return model

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

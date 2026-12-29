"""Async batched embeddings via Ollama /api/embed endpoint with retry handling."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

import httpx


class OllamaEmbedder:
    """Calls local Ollama /api/embed in batches, keeping weights outside Hub RAM."""

    def __init__(
        self,
        llm_base_url: str,
        model: str = "nomic-embed-text",
        batch_size: int = 16,
        max_retries: int = 2,
        api_key: str | None = None,
    ) -> None:
        self.embed_url = f"{llm_base_url.rstrip('/').removesuffix('/v1')}/api/embed"
        self.model = model
        self.batch_size = batch_size
        self.max_retries = max_retries
        token = (api_key or "").strip()
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._client = httpx.AsyncClient(timeout=30.0, headers=headers)

    async def close(self) -> None:
        """Close HTTP client pool."""
        await self._client.aclose()

    async def _post_batch(self, batch: list[str]) -> list[list[float]]:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = await self._client.post(
                    self.embed_url,
                    json={"model": self.model, "input": batch},
                )
                resp.raise_for_status()
                payload = resp.json()
                return [list(v) for v in payload.get("embeddings", [])]
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code < 500:
                    raise
                last_exc = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(0.1 * (2**attempt))
            except (httpx.HTTPError, OSError) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(0.1 * (2**attempt))
        assert last_exc is not None
        raise last_exc

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed texts in batches via Ollama /api/embed."""
        items = list(texts)
        vectors: list[list[float]] = []
        for idx in range(0, len(items), self.batch_size):
            batch = items[idx : idx + self.batch_size]
            vectors.extend(await self._post_batch(batch))
        return vectors

    async def embed_query(self, query: str) -> list[float] | None:
        """Embed a single search query, returning None if Ollama is unreachable."""
        try:
            vecs = await self.embed_texts([query])
            return vecs[0] if vecs else None
        except Exception:
            return None

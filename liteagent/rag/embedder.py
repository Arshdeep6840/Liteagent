"""Async batched embeddings via Ollama /api/embed endpoint."""

from __future__ import annotations

from collections.abc import Sequence

import httpx


class OllamaEmbedder:
    """Calls local Ollama /api/embed in batches, keeping weights outside Hub RAM."""

    def __init__(
        self,
        llm_base_url: str,
        model: str = "nomic-embed-text",
        batch_size: int = 16,
    ) -> None:
        self.embed_url = f"{llm_base_url.rstrip('/').removesuffix('/v1')}/api/embed"
        self.model = model
        self.batch_size = batch_size
        self._client = httpx.AsyncClient(timeout=30.0)

    async def close(self) -> None:
        """Close HTTP client pool."""
        await self._client.aclose()

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed texts in batches via Ollama /api/embed."""
        items = list(texts)
        vectors: list[list[float]] = []
        for idx in range(0, len(items), self.batch_size):
            batch = items[idx : idx + self.batch_size]
            resp = await self._client.post(
                self.embed_url,
                json={"model": self.model, "input": batch},
            )
            resp.raise_for_status()
            payload = resp.json()
            vectors.extend([list(v) for v in payload.get("embeddings", [])])
        return vectors

    async def embed_query(self, query: str) -> list[float] | None:
        """Embed a single search query, returning None if Ollama is unreachable."""
        try:
            vecs = await self.embed_texts([query])
            return vecs[0] if vecs else None
        except Exception:
            return None

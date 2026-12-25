"""Phase 2 hybrid RAG tests: sqlite-vec + FTS5 RRF, SHA-256 dedup, and <200ms latency."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx

from liteagent.config import Settings
from liteagent.db import Database
from liteagent.rag.embedder import OllamaEmbedder
from liteagent.rag.store import RAGStore


def _deterministic_embed(texts: list[str], dim: int = 8) -> list[list[float]]:
    vectors: list[list[float]] = []
    for text in texts:
        vec = [0.0] * dim
        for word in text.lower().split():
            vec[sum(ord(c) for c in word) % dim] += 1.0
        norm = sum(x * x for x in vec) ** 0.5 or 1.0
        vectors.append([x / norm for x in vec])
    return vectors


async def test_rag_dedup_ollama_batching_and_delete(tmp_path: Path) -> None:
    db = Database(tmp_path / "rag.db", embedding_dim=8)
    await db.initialize()
    assert db.sqlite_vec_loaded is True

    embed_calls: list[list[str]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        embed_calls.append(list(body["input"]))
        return httpx.Response(
            200,
            json={"embeddings": _deterministic_embed(list(body["input"]), dim=8)},
        )

    settings = Settings(api_token="a" * 32, db_path=tmp_path / "rag.db", embedding_dim=8)
    embedder = OllamaEmbedder(llm_base_url="http://127.0.0.1:11434/v1", batch_size=2)
    await embedder.close()
    embedder._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))

    store = RAGStore(settings=settings, db=db, embedder=embedder)
    await store.start()
    try:
        doc1 = await store.ingest_bytes(
            "arch.md",
            b"# Mesh\nTailscale Serve binds 127.0.0.1:8000.\n",
        )
        assert doc1["skipped"] is False
        assert len(embed_calls) == 1

        # Same content -> SHA-256 deduplicated without calling embedder again
        doc2 = await store.ingest_bytes(
            "arch.md",
            b"# Mesh\nTailscale Serve binds 127.0.0.1:8000.\n",
        )
        assert doc2["skipped"] is True
        assert len(embed_calls) == 1

        # Hybrid search returns cited chunk
        formatted = await store.search_formatted("Tailscale Serve", top_k=5)
        assert "[arch.md:L1-L2" in formatted
        assert "[UNTRUSTED_EXTERNAL_CONTENT" in formatted

        # Delete cascades chunks, FTS5, and vec0
        assert await db.delete_document(doc1["id"]) is True
        assert await store.search("Tailscale Serve", top_k=5) == []
    finally:
        await store.close()
        await embedder.close()


async def test_hybrid_search_10k_chunks_under_200ms(tmp_path: Path) -> None:
    db = Database(tmp_path / "perf.db", embedding_dim=8)
    await db.initialize()

    chunks = [
        {
            "text": (
                f"Entry {i}: "
                + ("Reciprocal Rank Fusion k=60 hybrid vector" if i == 8123 else "sample text")
            ),
            "metadata": {"start_line": i + 1, "end_line": i + 1},
        }
        for i in range(10_000)
    ]
    embeddings = _deterministic_embed([c["text"] for c in chunks], dim=8)
    await db.upsert_document_with_chunks(
        source_path="corpus.md",
        content_hash="h10k",
        chunks=chunks,
        embeddings=embeddings,
    )

    q_vec = _deterministic_embed(["Reciprocal Rank Fusion k=60"], dim=8)[0]
    t0 = time.perf_counter()
    hits = await db.search_hybrid("Reciprocal Rank Fusion k=60", q_vec, top_k=5)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert len(hits) == 5
    assert any("Entry 8123" in h["text"] for h in hits)
    assert elapsed_ms < 200.0, f"Hybrid search took {elapsed_ms:.1f}ms (>= 200ms)"


async def test_background_queue_concurrency(tmp_path: Path) -> None:
    db = Database(tmp_path / "bg.db", embedding_dim=8)
    await db.initialize()
    embedder = OllamaEmbedder(llm_base_url="http://127.0.0.1:11434/v1")

    async def _fake_embed(texts: list[str]) -> list[list[float]]:
        return _deterministic_embed(list(texts), dim=8)

    embedder.embed_texts = _fake_embed  # type: ignore[method-assign]
    settings = Settings(api_token="a" * 32, db_path=tmp_path / "bg.db", embedding_dim=8)
    store = RAGStore(settings=settings, db=db, embedder=embedder)
    await store.start()
    try:
        pending = await store.ingest_bytes("bg.txt", b"Background indexed text.", background=True)
        assert pending["status"] in {"pending", "indexing", "ready"}
        for _ in range(40):
            docs = await db.list_documents()
            if docs and docs[0]["status"] == "ready":
                break
            await asyncio.sleep(0.02)
        assert docs[0]["status"] == "ready"
    finally:
        await store.close()
        await embedder.close()

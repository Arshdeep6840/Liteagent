"""Phase 2 hybrid RAG tests: sqlite-vec + FTS5 RRF, SHA-256 dedup, and <200ms latency."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx

from liteagent.config import Settings
from liteagent.db import Database
from liteagent.rag.chunker import chunk_text
from liteagent.rag.embedder import OllamaEmbedder
from liteagent.rag.extractor import extract_text
from liteagent.rag.store import RAGStore

EVAL_DATASET_PATH = Path(__file__).resolve().parent / "evals" / "rag_eval_dataset.json"


def _build_minimal_pdf(text: str) -> bytes:
    """Build a valid single-page PDF containing `text` for pypdf extraction tests."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n"
        ),
        (
            f"4 0 obj << /Length {len(stream)} >> stream\n".encode("ascii")
            + stream
            + b"\nendstream endobj\n"
        ),
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(buf)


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


async def test_extractors_reindex_four_table_cascade_and_eval_recall(tmp_path: Path) -> None:
    assert "torch" not in sys.modules
    assert "sentence_transformers" not in sys.modules

    # 1. Verify .md, .txt, .py, and generated .pdf extraction + no mid-word split
    pdf_bytes = _build_minimal_pdf("LiteAgent PDF extraction works cleanly.")
    assert "LiteAgent PDF extraction works cleanly." in extract_text("spec.pdf", pdf_bytes)
    assert "def foo()" in extract_text("mod.py", b"def foo():\n    return 42\n")

    long_line = " ".join(f"word{i}" for i in range(120))
    chunks = chunk_text("long.txt", long_line, chunk_size_chars=220, overlap_ratio=0.15)
    assert len(chunks) > 1
    for c in chunks:
        assert len(c["text"]) <= 220

    # 2. Verify modified-file re-indexing & 4-table cascade delete
    db = Database(tmp_path / "reindex.db", embedding_dim=8)
    await db.initialize()
    embedder = OllamaEmbedder(llm_base_url="http://127.0.0.1:11434/v1")

    async def _fake_embed(texts: list[str]) -> list[list[float]]:
        return _deterministic_embed(list(texts), dim=8)

    embedder.embed_texts = _fake_embed  # type: ignore[method-assign]
    settings = Settings(api_token="a" * 32, db_path=tmp_path / "reindex.db", embedding_dim=8)
    store = RAGStore(settings=settings, db=db, embedder=embedder)
    await store.start()
    try:
        d1 = await store.ingest_bytes("notes.md", b"# V1\nalpha_legacy_token\n")
        d2 = await store.ingest_bytes("notes.md", b"# V2\nbeta_modern_token\n")
        assert d2["id"] == d1["id"]
        assert d2["skipped"] is False
        assert not any(
            "alpha_legacy_token" in r["text"]
            for r in await store.search("alpha_legacy_token", top_k=5)
        )
        assert len(await store.search("beta_modern_token", top_k=5)) == 1

        # Also ingest generated PDF
        d_pdf = await store.ingest_bytes("spec.pdf", pdf_bytes)
        assert d_pdf["status"] == "ready"

        assert await db.delete_document(d1["id"]) is True
        assert await db.delete_document(d_pdf["id"]) is True
        async with db.connect() as conn:
            for tbl in ("documents", "document_chunks", "chunks_fts", "chunk_embeddings"):
                cnt = (await (await conn.execute(f"SELECT COUNT(*) FROM {tbl};")).fetchone())[0]
                assert cnt == 0, f"Stale rows left in {tbl}"

        # 3. Evaluate rag_eval_dataset.json (>= 85% top-5 recall, zero fabricated sources)
        raw_ds = await asyncio.to_thread(EVAL_DATASET_PATH.read_text, encoding="utf-8")
        dataset = json.loads(raw_ds)
        valid_sources = {d["source_path"] for d in dataset["documents"]}
        for doc in dataset["documents"]:
            await store.ingest_bytes(doc["source_path"], doc["content"].encode("utf-8"))

        hits = 0
        for item in dataset["queries"]:
            results = await store.search(item["query"], top_k=5)
            sources = [r["source_path"] for r in results]
            assert all(s in valid_sources for s in sources)
            if item["expected_source"] in sources:
                hits += 1
        recall = hits / len(dataset["queries"])
        assert recall >= 0.85, f"Top-5 RAG recall {recall:.2%} < 85%"
    finally:
        await store.close()
        await embedder.close()

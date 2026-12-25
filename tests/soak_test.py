"""Resource soak test monitoring RSS, open FDs, WAL size, C-heap, and event_bus queues."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import psutil
from httpx import ASGITransport, AsyncClient
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel

from liteagent.rag.embedder import OllamaEmbedder
from liteagent.rag.store import RAGStore
from tests.test_api_stream import TEST_TOKEN, _build_test_app
from tests.test_rag_hybrid import _deterministic_embed


def _c_heap_bytes() -> int:
    if hasattr(psutil, "heap_trim"):
        psutil.heap_trim()
    if hasattr(psutil, "heap_info"):
        info = psutil.heap_info()
        return int(getattr(info, "heap_in_use", 0) or 0)
    return 0


async def run_soak(
    duration_seconds: float = 1800.0,
    sample_interval_seconds: float = 5.0,
) -> dict[str, Any]:
    """Run mixed SSE streams, HITL timeouts, and RAG queries while sampling every 5s."""
    proc = psutil.Process(os.getpid())

    async def fast_fn(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        yield "Soak OK"

    with tempfile.TemporaryDirectory() as tmp:
        app, settings = _build_test_app(
            Path(tmp),
            approval_timeout=0.1,
            model_factory=lambda _m: FunctionModel(stream_function=fast_fn),
        )
        headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

        async with app.router.lifespan_context(app):
            embedder = OllamaEmbedder(llm_base_url=settings.llm_base_url)

            async def _fake_embed(texts: list[str]) -> list[list[float]]:
                return _deterministic_embed(list(texts), dim=settings.embedding_dim)

            embedder.embed_texts = _fake_embed  # type: ignore[method-assign]
            rag_store = RAGStore(settings=settings, db=app.state.db, embedder=embedder)
            await rag_store.start()
            await rag_store.ingest_bytes("soak.md", b"# Soak\nLiteAgent WAL + sqlite-vec.\n")

            start_rss_mb = proc.memory_info().rss / (1024 * 1024)
            peak_rss_mb = start_rss_mb
            start_fds = proc.num_fds() if hasattr(proc, "num_fds") else 0
            max_fds = start_fds
            start_heap = _c_heap_bytes()
            end_heap = start_heap
            t0 = time.monotonic()
            last_sample = t0
            completed = 0

            try:
                async with AsyncClient(
                    transport=ASGITransport(app=app),
                    base_url="http://127.0.0.1:8000",
                ) as client:
                    while (time.monotonic() - t0) < duration_seconds:
                        r = await client.post(
                            "/api/v1/chat/stream",
                            headers=headers,
                            json={"prompt": f"Ping {completed}"},
                        )
                        assert r.status_code == 200
                        await rag_store.search("LiteAgent WAL", top_k=5)
                        h = await client.get("/api/v1/health")
                        assert h.status_code == 200
                        completed += 1

                        now = time.monotonic()
                        if (now - last_sample) >= sample_interval_seconds:
                            last_sample = now
                            cur_rss = proc.memory_info().rss / (1024 * 1024)
                            cur_fds = proc.num_fds() if hasattr(proc, "num_fds") else 0
                            peak_rss_mb = max(peak_rss_mb, cur_rss)
                            max_fds = max(max_fds, cur_fds)
                            end_heap = _c_heap_bytes()
            finally:
                await rag_store.close()
                await embedder.close()

            end_rss_mb = proc.memory_info().rss / (1024 * 1024)
            peak_rss_mb = max(peak_rss_mb, end_rss_mb)
            end_fds = proc.num_fds() if hasattr(proc, "num_fds") else 0
            end_heap = _c_heap_bytes()
            wal_path = settings.db_path.with_suffix(".db-wal")
            wal_kb = round(wal_path.stat().st_size / 1024, 2) if wal_path.exists() else 0.0
            leaked_subs = sum(len(s) for s in app.state.runtime.event_bus._subscribers.values())

    return {
        "iterations": completed,
        "start_rss_mb": round(start_rss_mb, 2),
        "peak_rss_mb": round(peak_rss_mb, 2),
        "end_rss_mb": round(end_rss_mb, 2),
        "start_fds": start_fds,
        "end_fds": end_fds,
        "fd_delta": end_fds - start_fds,
        "c_heap_delta_kb": round((end_heap - start_heap) / 1024, 2),
        "wal_kb": wal_kb,
        "leaked_subscribers": leaked_subs,
    }


async def test_soak_rss_and_fd_stability() -> None:
    """Fast 15-second pytest soak check ensuring < 300 MB RSS, bounded FDs, and 0 queue leaks."""
    report = await run_soak(duration_seconds=15.0, sample_interval_seconds=5.0)
    assert report["iterations"] >= 5
    assert report["peak_rss_mb"] < 300.0
    assert report["fd_delta"] < 10
    assert report["leaked_subscribers"] == 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Run LiteAgent soak test.")
    parser.add_argument("--duration-seconds", type=float, default=1800.0)
    parser.add_argument("--sample-interval-seconds", type=float, default=5.0)
    args = parser.parse_args()
    summary = asyncio.run(
        run_soak(
            duration_seconds=args.duration_seconds,
            sample_interval_seconds=args.sample_interval_seconds,
        )
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

"""Soak test monitoring psutil RSS, open FDs, and SQLite WAL stability."""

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

from tests.test_api_stream import TEST_TOKEN, _build_test_app


async def run_soak(duration_seconds: float = 2.0, iterations: int = 8) -> dict[str, Any]:
    """Run mixed streaming, session reads, and health checks while tracking RSS & FDs."""
    proc = psutil.Process(os.getpid())

    async def fast_fn(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        yield "Soak OK"

    with tempfile.TemporaryDirectory() as tmp:
        app, settings = _build_test_app(
            Path(tmp),
            model_factory=lambda _m: FunctionModel(stream_function=fast_fn),
        )
        headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

        async with app.router.lifespan_context(app):
            start_rss_mb = proc.memory_info().rss / (1024 * 1024)
            start_fds = proc.num_fds() if hasattr(proc, "num_fds") else 0
            t0 = time.monotonic()
            completed = 0

            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://127.0.0.1:8000",
            ) as client:
                while completed < iterations and (time.monotonic() - t0) < duration_seconds:
                    r = await client.post(
                        "/api/v1/chat/stream",
                        headers=headers,
                        json={"prompt": f"Ping {completed}"},
                    )
                    assert r.status_code == 200
                    h = await client.get("/api/v1/health")
                    assert h.status_code == 200
                    completed += 1

            end_rss_mb = proc.memory_info().rss / (1024 * 1024)
            end_fds = proc.num_fds() if hasattr(proc, "num_fds") else 0
            wal_path = settings.db_path.with_suffix(".db-wal")
            wal_kb = round(wal_path.stat().st_size / 1024, 2) if wal_path.exists() else 0.0

    return {
        "iterations": completed,
        "start_rss_mb": round(start_rss_mb, 2),
        "end_rss_mb": round(end_rss_mb, 2),
        "start_fds": start_fds,
        "end_fds": end_fds,
        "wal_kb": wal_kb,
    }


async def test_soak_rss_and_fd_stability() -> None:
    """Fast pytest soak check ensuring < 300 MB RSS and no FD leak."""
    report = await run_soak(duration_seconds=10.0, iterations=6)
    assert report["iterations"] == 6
    assert report["end_rss_mb"] < 300.0
    assert (report["end_fds"] - report["start_fds"]) < 10


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 30-minute LiteAgent soak test.")
    parser.add_argument("--duration-seconds", type=float, default=1800.0)
    parser.add_argument("--iterations", type=int, default=10000)
    args = parser.parse_args()
    summary = asyncio.run(
        run_soak(duration_seconds=args.duration_seconds, iterations=args.iterations)
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

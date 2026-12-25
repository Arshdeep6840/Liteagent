"""Tests for /api/v1/metrics 7-day aggregation and watch_model_upgrade regression gate."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from deploy.watch_model_upgrade import benchmark_candidate
from liteagent.api import metrics
from liteagent.config import Settings, get_settings
from liteagent.db import Database
from tests.test_api_stream import REPO_ROOT, TEST_TOKEN


async def test_metrics_auth_and_seven_day_aggregation(tmp_path: Path) -> None:
    settings = Settings(api_token=TEST_TOKEN, db_path=tmp_path / "metrics.db")
    db = Database(settings.db_path)
    await db.initialize()

    sess = await db.create_session("Metrics", settings.model)
    r1 = await db.create_task_run(sess["id"], status="completed")
    r2 = await db.create_task_run(sess["id"], status="completed")

    await db.record_run_metric(
        task_run_id=r1,
        model="qwen2.5:3b",
        route_stage="fast",
        ttft_ms=80.0,
        total_ms=200.0,
        step_count=1,
        first_attempt_valid=True,
    )
    await db.record_run_metric(
        task_run_id=r2,
        model="llama3.1:8b",
        route_stage="heavy",
        ttft_ms=160.0,
        total_ms=400.0,
        step_count=3,
        first_attempt_valid=False,
    )

    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.db = db
    app.include_router(metrics.router)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        assert (await client.get("/api/v1/metrics")).status_code == 401

        resp = await client.get(
            "/api/v1/metrics",
            headers={"Authorization": f"Bearer {TEST_TOKEN}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_runs"] == 2
        assert data["median_ttft_ms"] == 160.0
        assert data["schema_valid_rate"] == 0.5
        assert data["tool_retry_rate"] == 0.5
        assert data["route_split"] == {"fast": 1, "heavy": 1}
        assert data["peak_rss_mb"] < 300.0


async def test_watch_model_upgrade_cli_and_failure_gate() -> None:
    proc = await asyncio.to_thread(
        subprocess.run,
        [
            sys.executable,
            str(REPO_ROOT / "deploy" / "watch_model_upgrade.py"),
            "--baseline-model",
            "llama3.1:8b",
            "--candidate-model",
            "qwen3:8b",
            "--mode",
            "mock",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Schema compliance" in proc.stdout

    # Failing candidate (< 95% schema compliance)
    bad = await benchmark_candidate("bad-model", mock=True, simulate_invalid_count=3)
    assert bad["schema_compliance_pct"] < 95.0
    assert bad["passed"] is False

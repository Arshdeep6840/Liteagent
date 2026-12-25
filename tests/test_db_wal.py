"""SQLite WAL mode, per-connection pragmas, constraints, and concurrency tests."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from liteagent.db import Database


async def test_wal_mode_and_per_connection_pragmas(tmp_path: Path) -> None:
    db = Database(tmp_path / "liteagent.db")
    mode = await db.initialize()
    assert mode == "wal"

    async with db.connect() as conn:
        fk = (await (await conn.execute("PRAGMA foreign_keys;")).fetchone())[0]
        timeout = (await (await conn.execute("PRAGMA busy_timeout;")).fetchone())[0]
        assert fk == 1
        assert timeout == 5000


async def test_foreign_key_and_check_constraints(tmp_path: Path) -> None:
    db = Database(tmp_path / "constraints.db")
    await db.initialize()

    # FK violation on missing session_id
    with pytest.raises(sqlite3.IntegrityError):
        await db.add_message("nonexistent-session", "user", "hello")

    session = await db.create_session("Test Session", "qwen3:8b")

    # CHECK violation on invalid message role
    with pytest.raises(sqlite3.IntegrityError):
        await db.add_message(session["id"], "invalid_role", "hello")

    # CHECK violation on invalid task_run status
    with pytest.raises(sqlite3.IntegrityError):
        await db.create_task_run(session["id"], status="unknown_status")

    run_id = await db.create_task_run(session["id"], status="running")

    # CHECK violation on invalid risk_tier in tool_audit_log
    with pytest.raises(sqlite3.IntegrityError):
        await db.log_tool_audit(
            task_run_id=run_id,
            tool_name="write_file",
            risk_tier=99,
            args_json="{}",
            approval_status="approved",
        )


async def test_40_concurrent_wal_reads_and_writes(tmp_path: Path) -> None:
    db = Database(tmp_path / "concurrent.db")
    await db.initialize()
    session = await db.create_session("Concurrent WAL", "qwen3:8b")

    async def writer(idx: int) -> None:
        await db.add_message(session["id"], "user", f"message-{idx}", token_count=3)

    async def reader() -> int:
        rows = await db.list_messages(session["id"])
        return len(rows)

    await asyncio.gather(*(writer(i) for i in range(20)), *(reader() for _ in range(20)))
    final_rows = await db.list_messages(session["id"])
    assert len(final_rows) == 20

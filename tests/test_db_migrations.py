"""Tests for SQLite PRAGMA user_version migration runner and rollback safety."""

from __future__ import annotations

from pathlib import Path

import aiosqlite
import pytest
from httpx import ASGITransport, AsyncClient

from liteagent.db import MIGRATIONS, Database, _migrate_v1_baseline
from tests.test_api_stream import _build_test_app


async def test_fresh_db_sets_user_version_and_reports_in_health(tmp_path: Path) -> None:
    app, _ = _build_test_app(tmp_path)
    async with app.router.lifespan_context(app):
        assert await app.state.db.get_schema_version() == len(MIGRATIONS)
        # Idempotent re-run
        await app.state.db.init_schema()
        assert await app.state.db.get_schema_version() == len(MIGRATIONS)

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            h = (await client.get("/api/v1/health")).json()
            assert h["schema_version"] == len(MIGRATIONS)


async def test_upgrade_from_user_version_zero_preserves_data(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    async with aiosqlite.connect(db_path) as conn:
        await conn.execute(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                active_model TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        await conn.execute(
            """
            INSERT INTO sessions (id, title, active_model, created_at, updated_at)
            VALUES (
                's-legacy', 'Legacy Chat', 'llama3.1:8b',
                '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
            );
            """
        )
        await conn.execute("PRAGMA user_version = 0;")
        await conn.commit()

    db = Database(db_path)
    await db.initialize()
    assert await db.get_schema_version() == len(MIGRATIONS)
    sess = await db.get_session("s-legacy")
    assert sess is not None and sess["title"] == "Legacy Chat"


async def test_failed_migration_rolls_back_atomically(tmp_path: Path) -> None:
    db = Database(tmp_path / "rollback.db")
<<<<<<< HEAD
    await db.initialize()
    current_version = await db.get_schema_version()
    assert current_version == len(MIGRATIONS)
=======
    await db.run_migrations([(1, _migrate_v1_baseline)])
    assert await db.get_schema_version() == 1
>>>>>>> fccd8bce5157d41ea0481f46aa6b138cfc7f10f0

    async def _bad_v2(conn: aiosqlite.Connection) -> None:
        await conn.execute("CREATE TABLE temp_v2 (id INTEGER PRIMARY KEY);")
        raise RuntimeError("simulated migration failure")

    next_version = current_version + 1
    with pytest.raises(RuntimeError, match="simulated migration failure"):
        await db.run_migrations(
            [(current_version, _migrate_v1_baseline), (next_version, _bad_v2)]
        )

    assert await db.get_schema_version() == current_version
    async with db.connect() as conn:
        row = await (
            await conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='temp_v2';"
            )
        ).fetchone()
        assert row is None

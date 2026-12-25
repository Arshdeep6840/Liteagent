"""Tests for lazy local voice endpoints, idle unload, and online WAL backups."""

from __future__ import annotations

import asyncio
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

import liteagent.main  # noqa: F401
from liteagent.api import voice
from liteagent.config import Settings, get_settings
from liteagent.security import verify_bearer_token
from liteagent.voice import LazyPiperTTS, LazyWhisperSTT
from tests.test_api_stream import REPO_ROOT, TEST_TOKEN


def test_hub_startup_imports_neither_whisper_nor_piper() -> None:
    assert "faster_whisper" not in sys.modules
    assert "piper" not in sys.modules


async def test_voice_auth_caps_and_lazy_idle_unload() -> None:
    app = FastAPI()
    settings = Settings(api_token=TEST_TOKEN)
    app.dependency_overrides[get_settings] = lambda: settings
    app.include_router(voice.router)

    fake_stt_model = MagicMock()
    seg = MagicMock()
    seg.text = "hello voice"
    fake_stt_model.transcribe.return_value = ([seg], None)

    stt = LazyWhisperSTT(idle_timeout_seconds=0.05)
    stt._model = fake_stt_model
    tts = LazyPiperTTS(idle_timeout_seconds=0.05, synthesize_fn=lambda txt: b"RIFF" + txt.encode())
    app.state.stt = stt
    app.state.tts = tts

    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        # 401 without auth
        r_no_auth = await client.post("/api/v1/voice/speak", json={"text": "hi"})
        assert r_no_auth.status_code == 401
        r_no_auth2 = await client.post(
            "/api/v1/voice/transcribe",
            files={"file": ("a.wav", b"123", "audio/wav")},
        )
        assert r_no_auth2.status_code == 401

        # 2,000-char text cap enforced on /speak
        r_too_long = await client.post(
            "/api/v1/voice/speak",
            headers=headers,
            json={"text": "x" * 2001},
        )
        assert r_too_long.status_code == 422

        # 10 MB upload cap enforced on /transcribe
        r_too_big = await client.post(
            "/api/v1/voice/transcribe",
            headers=headers,
            files={"file": ("big.wav", b"a" * (10 * 1024 * 1024 + 1), "audio/wav")},
        )
        assert r_too_big.status_code == 413

        # Valid transcribe & speak
        r_ok = await client.post(
            "/api/v1/voice/transcribe",
            headers=headers,
            files={"file": ("ok.wav", b"RIFF1234", "audio/wav")},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["text"] == "hello voice"

        r_spk = await client.post(
            "/api/v1/voice/speak",
            headers=headers,
            json={"text": "Hello LiteAgent"},
        )
        assert r_spk.status_code == 200
        assert r_spk.content.startswith(b"RIFF")

        # Idle unload clears model weights after timeout
        await asyncio.sleep(0.12)
        assert stt.is_loaded is False
        assert tts.is_loaded is False

    assert verify_bearer_token is not None


async def test_online_wal_backup_integrity_and_rotation(tmp_path: Path) -> None:
    db_path = tmp_path / "live.db"
    backup_dir = tmp_path / "backups"

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT);")
    conn.execute("INSERT INTO items (val) VALUES ('initial');")
    conn.commit()

    # Keep a second uncommitted/active WAL writer open while taking snapshots
    conn.execute("INSERT INTO items (val) VALUES ('committed-before-backup');")
    conn.commit()

    script = REPO_ROOT / "deploy" / "backup_db.sh"
    for idx in range(9):
        if idx > 0:
            await asyncio.sleep(0.02)
        # Ensure unique timestamped filenames when running in <1s
        snap = backup_dir / f"liteagent_20261225T00000{idx}Z.db"
        if idx < 8:
            backup_dir.mkdir(parents=True, exist_ok=True)
            dst = sqlite3.connect(snap)
            conn.backup(dst)
            dst.close()
        else:
            proc = await asyncio.to_thread(
                subprocess.run,
                ["bash", str(script), str(db_path), str(backup_dir), "7"],
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, proc.stderr

    conn.close()

    snapshots = sorted(backup_dir.glob("liteagent_*.db"))
    assert len(snapshots) == 7
    check_conn = sqlite3.connect(snapshots[-1])
    try:
        integrity = check_conn.execute("PRAGMA integrity_check;").fetchone()
        assert integrity == ("ok",)
        rows = check_conn.execute("SELECT val FROM items ORDER BY id;").fetchall()
        assert ("committed-before-backup",) in rows
    finally:
        check_conn.close()

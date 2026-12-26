"""Real tests for Voice Assistant: EnergyVAD, wake-phrase dedup, schema v7 settings, WS auth."""

from __future__ import annotations

import math
import struct
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from liteagent.api import tokens as tokens_api
from liteagent.api import voice as voice_api
from liteagent.config import Settings, get_settings
from liteagent.db import Database
from liteagent.voice import (
    EnergyVAD,
    LazyPiperTTS,
    LazyWhisperSTT,
    OpenWakeWordEngine,
    VoiceCommandOrchestrator,
    strip_wake_phrase,
)


def _pcm16_sine(
    freq_hz: float,
    amplitude: float,
    num_samples: int,
    sample_rate: int = 16000,
) -> bytes:
    """Generate real little-endian 16-bit PCM tone or silence."""
    samples = [
        int(
            max(
                -1.0,
                min(1.0, amplitude * math.sin(2.0 * math.pi * freq_hz * i / sample_rate)),
            )
            * 32767
        )
        for i in range(num_samples)
    ]
    return struct.pack(f"<{num_samples}h", *samples)


def test_energy_vad_detects_speech_start_and_silence_end() -> None:
    vad = EnergyVAD(sample_rate=16000, silence_timeout_ms=480, min_speech_ms=160)
    frame_samples = 1280  # 80 ms per frame
    silence = _pcm16_sine(0.0, 0.0, frame_samples)
    speech = _pcm16_sine(440.0, 0.25, frame_samples)

    started = False
    ended = False

    # Initial silence -> no speech
    for _ in range(4):
        st = vad.process_frame(silence)
        assert not st.speech_started and not st.utterance_ended

    # Speech frames -> speech_started triggers after >= 160 ms
    for _ in range(5):
        st = vad.process_frame(speech)
        if st.speech_started:
            started = True
    assert started is True

    # Trailing silence >= 480 ms -> utterance_ended triggers cleanly
    for _ in range(8):
        st = vad.process_frame(silence)
        if st.utterance_ended:
            ended = True
            break
    assert ended is True


def test_wake_phrase_strip_and_duplicate_cooldown() -> None:
    assert strip_wake_phrase("Hey Lite, what's the weather today?") == (
        "what's the weather today?",
        True,
    )
    assert strip_wake_phrase("hey light open chrome") == ("open chrome", True)
    assert strip_wake_phrase("Check my system status") == ("Check my system status", False)

    orch = VoiceCommandOrchestrator(cooldown_seconds=2.0)
    r1 = orch.prepare("Hey Lite, open Chrome")
    assert r1.command_text == "open Chrome"
    assert r1.wake_phrase_stripped is True
    assert r1.deduplicated is False

    # Immediate repeat suppressed
    r2 = orch.prepare("Hey Lite, open Chrome")
    assert r2.command_text == ""
    assert r2.deduplicated is True

    # Different command passes immediately
    r3 = orch.prepare("Hey Lite, check system status")
    assert r3.command_text == "check system status"
    assert r3.deduplicated is False

    cue = orch.confirmation_prompt_for_tool("whatsapp_send_message", 2)
    assert "whatsapp send message" in cue.lower()
    assert "tier 2" in cue.lower()


async def _build_voice_app(tmp_path: Path) -> tuple[FastAPI, Settings]:
    settings = Settings(
        api_token="v" * 32,
        db_path=tmp_path / "voice.db",
        workspace_root=tmp_path / "ws",
    )
    settings.workspace_root.mkdir(parents=True, exist_ok=True)
    db = Database(db_path=settings.db_path)
    await db.init_schema()
    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings
    app.state.db = db
    app.state.stt = LazyWhisperSTT()
    app.state.tts = LazyPiperTTS()
    app.state.wakeword = OpenWakeWordEngine(model_path=str(tmp_path / "missing_hey_lite.onnx"))
    app.state.voice_orchestrator = VoiceCommandOrchestrator()
    app.include_router(tokens_api.router)
    app.include_router(voice_api.router)
    app.include_router(voice_api.ws_router)
    return app, settings


async def test_voice_settings_per_user_isolation_persistence_and_honest_status(
    tmp_path: Path,
) -> None:
    app1, _ = await _build_voice_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app1), base_url="http://test") as client:
        ta = (await client.post("/api/v1/tokens/generate", json={"label": "va"})).json()["token"]
        tb = (await client.post("/api/v1/tokens/generate", json={"label": "vb"})).json()["token"]
        ha = {"Authorization": f"Bearer {ta}"}
        hb = {"Authorization": f"Bearer {tb}"}

        # Honest status check (missing model must NOT report available=True)
        st = (await client.get("/api/v1/voice/status", headers=ha)).json()
        assert st["wakeword_available"] is False
        assert st["wakeword_model_exists"] is False
        assert "Apache 2.0" in st["wakeword_license"]

        # Update user A settings
        put = await client.put(
            "/api/v1/voice/settings",
            headers=ha,
            json={
                "enabled": True,
                "wake_word_enabled": True,
                "wake_phrase": "Hey Lite",
                "mode": "continuous",
                "tts_enabled": True,
                "language": "en-IN",
                "speech_speed": 1.3,
                "silence_timeout_ms": 2000,
            },
        )
        assert put.status_code == 200
        assert put.json()["language"] == "en-IN"
        assert put.json()["speech_speed"] == 1.3

        # User B remains completely isolated on defaults
        sb = (await client.get("/api/v1/voice/settings", headers=hb)).json()
        assert sb["enabled"] is False
        assert sb["language"] == "en-US"

        # Command orchestrator endpoint strips wake phrase
        cmd = (
            await client.post(
                "/api/v1/voice/command",
                headers=ha,
                json={"text": "Hey Lite, search for Python tutorials"},
            )
        ).json()
        assert cmd["command_text"] == "search for Python tutorials"
        assert cmd["wake_phrase_stripped"] is True

    # Reopen DB to verify persistence across backend restart
    app2, _ = await _build_voice_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://test") as client2:
        sa = (await client2.get("/api/v1/voice/settings", headers=ha)).json()
        assert sa["enabled"] is True
        assert sa["mode"] == "continuous"
        assert sa["silence_timeout_ms"] == 2000


async def test_wakeword_websocket_auth_and_honest_unavailable(tmp_path: Path) -> None:
    app, settings = await _build_voice_app(tmp_path)
    with TestClient(app) as tc:
        # Bad auth rejected with 4401
        with tc.websocket_connect("/api/v1/voice/wakeword") as ws:
            ws.send_json({"type": "auth", "token": "wrong-token"})
            err = ws.receive_json()
            assert err["type"] == "error"

        # Valid auth gets honest 'unavailable' frame (never fakes detection)
        with tc.websocket_connect("/api/v1/voice/wakeword") as ws:
            ws.send_json({"type": "auth", "token": settings.api_token.get_secret_value()})
            msg = ws.receive_json()
            assert msg["type"] == "unavailable"
            assert msg["model_exists"] is False

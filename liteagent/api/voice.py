"""Protected /api/v1/voice/* endpoints: status, settings, STT, TTS, command, wake-word WS."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import secrets
from typing import Annotated, Any, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field

from liteagent.security import AuthPrincipal, get_current_principal, verify_bearer_token

MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB cap

router = APIRouter(
    prefix="/api/v1/voice",
    tags=["voice"],
    dependencies=[Depends(verify_bearer_token)],
)

# WebSocket route authenticates via initial JSON auth frame or Authorization header.
ws_router = APIRouter(prefix="/api/v1/voice", tags=["voice-ws"])


class SpeakRequest(BaseModel):
    """Text-to-speech synthesis payload (capped at 2,000 chars)."""

    text: str = Field(min_length=1, max_length=2000)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)


class VoiceSettingsUpdateRequest(BaseModel):
    """Validated per-user Voice Assistant & Wake Word settings."""

    enabled: bool = False
    wake_word_enabled: bool = False
    wake_phrase: str = Field(default="Hey Lite", min_length=2, max_length=64)
    mode: Literal["push_to_talk", "continuous"] = "push_to_talk"
    tts_enabled: bool = True
    microphone_id: str = Field(default="", max_length=200)
    language: str = Field(default="en-US", min_length=2, max_length=32)
    voice_name: str = Field(default="", max_length=120)
    speech_speed: float = Field(default=1.0, ge=0.5, le=2.0)
    silence_timeout_ms: int = Field(default=1500, ge=500, le=5000)
    save_recordings: bool = False
    wake_word_threshold: float = Field(default=0.5, ge=0.1, le=0.95)


class VoiceCommandRequest(BaseModel):
    """Recognized voice utterance to normalize (strip wake phrase + dedup cooldown)."""

    text: str = Field(min_length=1, max_length=4000)
    wake_phrase: str = Field(default="Hey Lite", max_length=64)


@router.get("/status")
async def voice_status(request: Request) -> dict[str, Any]:
    """Return honest live availability for local STT, TTS, and acoustic wake-word engines."""
    ww = getattr(request.app.state, "wakeword", None)
    ww_pkg = bool(ww.package_installed) if ww is not None else False
    ww_model_exists = bool(ww.model_exists) if ww is not None else False
    ww_available = bool(ww.available) if ww is not None else False
    ww_loaded = bool(ww.model_loaded) if ww is not None else False
    ww_load_error = str(getattr(ww, "load_error", "") or "") if ww is not None else ""
    ww_pretrained = list(getattr(ww, "pretrained_models", []) or []) if ww is not None else []
    stt_pkg = importlib.util.find_spec("faster_whisper") is not None
    tts_pkg = (
        importlib.util.find_spec("piper") is not None
        or importlib.util.find_spec("piper_tts") is not None
    )
    tts_obj = getattr(request.app.state, "tts", None)
    tts_model_exists = (
        bool(getattr(tts_obj, "model_exists", False)) if tts_obj is not None else False
    )

    return {
        "stt_available": stt_pkg,
        "stt_engine": "faster-whisper" if stt_pkg else "unavailable",
        "tts_available": tts_pkg and (tts_model_exists or tts_obj is None),
        "tts_package_installed": tts_pkg,
        "tts_model_exists": tts_model_exists,
        "tts_engine": "piper-tts" if tts_pkg else "unavailable",
        "wakeword_engine": "openwakeword",
        "wakeword_package_installed": ww_pkg,
        "wakeword_model_exists": ww_model_exists,
        "wakeword_available": ww_available,
        "wakeword_model_loaded": ww_loaded,
        "wakeword_pretrained_models": ww_pretrained,
        "wakeword_load_error": ww_load_error,
        "wakeword_model_path": ww.model_path if ww is not None else "",
        "wakeword_phrase": ww.phrase if ww is not None else "Hey Lite",
        "wakeword_license": ww.license_info if ww is not None else "",
        "setup_docs": "docs/VOICE_SETUP.md",
        "platform_notes": {
            "web": (
                "Local acoustic wake-word requires openWakeWord + hey_lite.onnx on the Hub "
                "or desktop listener. Push-to-talk + Web Speech fallback works interactively."
            ),
            "android": (
                "Foreground listening works with RECORD_AUDIO permission. Background wake-word "
                "requires an explicit foreground service with persistent notification."
            ),
            "ios": (
                "iOS restricts continuous background microphone listening for third-party apps. "
                "Foreground Push-to-Talk & Shortcuts are supported; background wake-word is not."
            ),
            "desktop": (
                "Run scripts/desktop_wakeword.py for 100% local openWakeWord microphone listening "
                "while minimized (releases mic cleanly on exit/disable)."
            ),
        },
    }


@router.get("/settings")
async def get_voice_settings(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Retrieve persisted voice settings isolated to the caller's token."""
    return await request.app.state.db.get_voice_settings(principal.user_id)


@router.put("/settings")
async def update_voice_settings(
    body: VoiceSettingsUpdateRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Persist caller-isolated voice assistant settings immediately.

    Supports both full PUT payloads and partial updates: omitted fields keep
    their previously persisted values instead of resetting to defaults.
    """
    existing = await request.app.state.db.get_voice_settings(principal.user_id)
    merged = dict(existing)
    update = body.model_dump()
    for field_name in body.model_fields_set:
        merged[field_name] = update[field_name]
    return await request.app.state.db.upsert_voice_settings(
        principal.user_id,
        merged,
    )


@router.post("/command")
async def prepare_voice_command(
    body: VoiceCommandRequest,
    request: Request,
) -> dict[str, Any]:
    """Strip leading wake phrase and suppress duplicate wake triggers within cooldown."""
    orch = getattr(request.app.state, "voice_orchestrator", None)
    if orch is None:
        from liteagent.voice.orchestrator import VoiceCommandOrchestrator

        orch = VoiceCommandOrchestrator()
    res = orch.prepare(body.text, wake_phrase=body.wake_phrase)
    return {
        "command_text": res.command_text,
        "wake_phrase_stripped": res.wake_phrase_stripped,
        "deduplicated": res.deduplicated,
        "reason": res.reason,
    }


@router.post("/transcribe")
async def transcribe_audio(
    request: Request,
    file: Annotated[UploadFile, File()],
) -> dict[str, str]:
    """Transcribe uploaded audio bytes locally via lazy-loaded faster-whisper."""
    audio_bytes = await file.read()
    if not audio_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Audio upload is empty.",
        )
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Audio upload exceeds 10 MB limit.",
        )
    try:
        text = await request.app.state.stt.transcribe(audio_bytes)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    return {"text": text}


@router.post("/speak")
async def speak_text(body: SpeakRequest, request: Request) -> Response:
    """Synthesize speech WAV audio locally via lazy-loaded piper-tts."""
    try:
        wav_bytes = await request.app.state.tts.synthesize(body.text, speed=body.speed)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    return Response(content=wav_bytes, media_type="audio/wav")


@ws_router.websocket("/wakeword")
async def wakeword_websocket(websocket: WebSocket) -> None:
    """Optional Hub-side real openWakeWord stream for 16kHz mono PCM16 frames.

    Clients must authenticate via Authorization header OR an initial JSON frame
    `{"type": "auth", "token": "..."}`. Closes honestly with status JSON if
    `openwakeword` or the `hey_lite.onnx` model file is not installed.
    """
    await websocket.accept()
    settings = getattr(websocket.app.state, "settings", None)
    master = settings.api_token.get_secret_value() if settings is not None else ""
    auth_hdr = websocket.headers.get("authorization", "")
    presented = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
    init_threshold: Any = None

    if not presented:
        try:
            init_raw = await websocket.receive_text()
            init_msg = json.loads(init_raw)
            if init_msg.get("type") == "auth":
                presented = str(init_msg.get("token", "")).strip()
                if init_msg.get("threshold") is not None:
                    init_threshold = float(init_msg["threshold"])
        except Exception:
            await websocket.close(code=4401)
            return

    ok = bool(presented and master and secrets.compare_digest(presented, master))
    if not ok and presented:
        import hashlib

        db = getattr(websocket.app.state, "db", None)
        if db is not None:
            digest = hashlib.sha256(presented.encode("utf-8")).hexdigest()
            tok_row = await db.lookup_user_token(digest)
            ok = tok_row is not None
    if not ok:
        await websocket.send_json({"type": "error", "detail": "Unauthorized"})
        await websocket.close(code=4401)
        return

    ww = getattr(websocket.app.state, "wakeword", None)
    if ww is None or not ww.available:
        await websocket.send_json(
            {
                "type": "unavailable",
                "engine": "openwakeword",
                "package_installed": bool(ww.package_installed) if ww else False,
                "model_exists": bool(ww.model_exists) if ww else False,
                "detail": (
                    "Local acoustic wake-word engine or hey_lite.onnx model is not installed. "
                    "See docs/VOICE_SETUP.md."
                ),
            }
        )
        await websocket.close(code=1000)
        return

    if init_threshold is not None:
        ww.threshold = max(0.1, min(float(init_threshold), 0.95))

    loaded = await asyncio.to_thread(ww.load)
    if not loaded or not ww.model_loaded:
        await websocket.send_json(
            {
                "type": "unavailable",
                "engine": "openwakeword",
                "package_installed": bool(ww.package_installed),
                "model_exists": bool(ww.model_exists),
                "detail": (
                    "Failed to load hey_lite.onnx: "
                    f"{getattr(ww, 'load_error', '') or 'unknown error'}"
                ),
            }
        )
        await websocket.close(code=1011)
        return

    await websocket.send_json(
        {
            "type": "ready",
            "engine": ww.engine_name,
            "phrase": ww.phrase,
            "sample_rate": 16000,
            "threshold": ww.threshold,
        }
    )
    pcm_buf = bytearray()
    frame_bytes = 1280 * 2  # 80 ms @ 16 kHz mono PCM16 (openWakeWord native chunk)
    try:
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            chunk = msg.get("bytes")
            if chunk:
                pcm_buf.extend(chunk)
                while len(pcm_buf) >= frame_bytes:
                    frame = bytes(pcm_buf[:frame_bytes])
                    del pcm_buf[:frame_bytes]
                    det = await asyncio.to_thread(ww.process_frame, frame)
                    if det.detected:
                        pcm_buf.clear()
                        await websocket.send_json(
                            {
                                "type": "wake_detected",
                                "phrase": det.phrase,
                                "score": det.score,
                                "model": det.model_name,
                            }
                        )
                        break
            elif msg.get("text"):
                try:
                    cmd = json.loads(msg["text"])
                    if cmd.get("type") == "reset":
                        pcm_buf.clear()
                        ww.reset()
                    elif cmd.get("type") == "stop":
                        break
                except Exception:
                    continue
    except WebSocketDisconnect:
        pass
    finally:
        pcm_buf.clear()
        ww.reset()

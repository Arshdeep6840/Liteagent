"""Protected /api/v1/voice/{transcribe,speak} endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from pydantic import BaseModel, Field

from liteagent.security import verify_bearer_token

MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB cap

router = APIRouter(
    prefix="/api/v1/voice",
    tags=["voice"],
    dependencies=[Depends(verify_bearer_token)],
)


class SpeakRequest(BaseModel):
    """Text-to-speech synthesis payload (capped at 2,000 chars)."""

    text: str = Field(min_length=1, max_length=2000)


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
        wav_bytes = await request.app.state.tts.synthesize(body.text)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    return Response(content=wav_bytes, media_type="audio/wav")

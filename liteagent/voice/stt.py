"""Lazy-loaded faster-whisper (INT8) STT wrapper with 5-minute idle unload."""

from __future__ import annotations

import asyncio
import gc
import io
from collections.abc import Callable
from typing import Any


class LazyWhisperSTT:
    """Loads faster-whisper INT8 on demand and unloads after 5 minutes of silence."""

    def __init__(
        self,
        model_size: str = "base.en",
        idle_timeout_seconds: float = 300.0,
        transcribe_fn: Callable[[bytes], str] | None = None,
    ) -> None:
        self.model_size = model_size
        self.idle_timeout_seconds = idle_timeout_seconds
        self._transcribe_fn = transcribe_fn
        self._model: Any = None
        self._unload_task: asyncio.Task[None] | None = None

    @property
    def is_loaded(self) -> bool:
        """Return whether the Whisper model is currently resident in memory."""
        return self._model is not None

    def _schedule_unload(self) -> None:
        if self._unload_task is not None and not self._unload_task.done():
            self._unload_task.cancel()
        try:
            loop = asyncio.get_running_loop()
            self._unload_task = loop.create_task(self._idle_unload())
        except RuntimeError:
            pass

    async def _idle_unload(self) -> None:
        await asyncio.sleep(self.idle_timeout_seconds)
        self.unload()

    def unload(self) -> None:
        """Release model weights from memory."""
        self._model = None
        gc.collect()

    def _ensure_loaded(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "faster-whisper is not installed. Install optional voice extra: "
                "uv sync --extra voice"
            ) from exc
        self._model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
        return self._model

    async def transcribe(self, audio_bytes: bytes) -> str:
        """Transcribe uploaded audio bytes to text."""
        self._schedule_unload()
        if self._transcribe_fn is not None:
            return await asyncio.to_thread(self._transcribe_fn, audio_bytes)

        def _run() -> str:
            model = self._ensure_loaded()
            segments, _ = model.transcribe(io.BytesIO(audio_bytes))
            return " ".join(seg.text.strip() for seg in segments if seg.text).strip()

        return await asyncio.to_thread(_run)

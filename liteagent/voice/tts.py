"""Lazy-loaded piper-tts ONNX voice synthesizer with 5-minute idle unload."""

from __future__ import annotations

import asyncio
import gc
import io
import os
import wave
from collections.abc import Callable
from typing import Any


class LazyPiperTTS:
    """Loads piper-tts ONNX model on demand and unloads after 5 minutes of silence."""

    def __init__(
        self,
        model_path: str | None = None,
        idle_timeout_seconds: float = 300.0,
        synthesize_fn: Callable[[str], bytes] | None = None,
    ) -> None:
        self.model_path = model_path or os.environ.get(
            "LITEAGENT_PIPER_MODEL_PATH",
            "en_US-lessac-medium.onnx",
        )
        self.idle_timeout_seconds = idle_timeout_seconds
        self._synthesize_fn = synthesize_fn
        self._voice: Any = None
        self._unload_task: asyncio.Task[None] | None = None

    @property
    def is_loaded(self) -> bool:
        """Return whether the Piper ONNX voice is currently resident in memory."""
        return self._voice is not None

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
        """Release Piper ONNX weights from memory."""
        self._voice = None
        gc.collect()

    def _ensure_loaded(self) -> Any:
        if self._voice is not None:
            return self._voice
        try:
            from piper.voice import PiperVoice  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "piper-tts is not installed. Install optional voice extra: "
                "uv sync --extra voice"
            ) from exc
        self._voice = PiperVoice.load(self.model_path)
        return self._voice

    async def synthesize(self, text: str) -> bytes:
        """Synthesize text to WAV bytes locally."""
        self._schedule_unload()
        if self._synthesize_fn is not None:
            return await asyncio.to_thread(self._synthesize_fn, text)

        def _run() -> bytes:
            voice = self._ensure_loaded()
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wav_file:
                voice.synthesize(text, wav_file)
            return buf.getvalue()

        return await asyncio.to_thread(_run)

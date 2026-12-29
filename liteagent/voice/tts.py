"""Lazy-loaded piper-tts ONNX voice synthesizer with 5-minute idle unload."""

from __future__ import annotations

import asyncio
import gc
import io
import os
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any


class LazyPiperTTS:
    """Loads piper-tts ONNX model on demand and unloads after 5 minutes of silence."""

    def __init__(
        self,
        model_path: str | None = None,
        idle_timeout_seconds: float = 300.0,
        synthesize_fn: Callable[[str], bytes] | None = None,
    ) -> None:
        env_path = os.environ.get("LITEAGENT_PIPER_MODEL_PATH", "").strip()
        default_cand = Path("data/models/en_US-lessac-medium.onnx")
        resolved_default = (
            str(default_cand) if default_cand.is_file() else "en_US-lessac-medium.onnx"
        )
        self.model_path = model_path or env_path or resolved_default
        self.idle_timeout_seconds = idle_timeout_seconds
        self._synthesize_fn = synthesize_fn
        self._voice: Any = None
        self._unload_task: asyncio.Task[None] | None = None

    @property
    def is_loaded(self) -> bool:
        """Return whether the Piper ONNX voice is currently resident in memory."""
        return self._voice is not None

    @property
    def model_exists(self) -> bool:
        """Return whether the configured Piper ONNX model file exists on disk."""
        return Path(self.model_path).is_file()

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
            try:
                from piper_tts.voice import PiperVoice  # type: ignore[import-not-found]
            except ImportError:
                from piper.voice import PiperVoice  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "piper-tts is not installed. Install optional voice extra: "
                "uv sync --extra voice"
            ) from exc
        self._voice = PiperVoice.load(self.model_path)
        return self._voice

    @staticmethod
    def _synthesis_config(speed: float) -> Any:
        try:
            try:
                from piper_tts.config import SynthesisConfig  # type: ignore[import-not-found]
            except ImportError:
                from piper.config import SynthesisConfig  # type: ignore[import-not-found]
        except ImportError:
            return None
        clamped = max(0.5, min(float(speed), 2.0))
        return SynthesisConfig(length_scale=1.0 / clamped, normalize_audio=True, volume=1.0)

    async def synthesize(self, text: str, speed: float = 1.0) -> bytes:
        """Synthesize text to WAV bytes locally (optional speed 0.5x-2.0x)."""
        self._schedule_unload()
        if self._synthesize_fn is not None:
            return await asyncio.to_thread(self._synthesize_fn, text)

        def _run() -> bytes:
            voice = self._ensure_loaded()
            cfg = self._synthesis_config(speed)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wav_file:
                synthesize_wav = getattr(voice, "synthesize_wav", None)
                if callable(synthesize_wav) and cfg is not None:
                    synthesize_wav(text, wav_file, syn_config=cfg)
                elif callable(synthesize_wav):
                    synthesize_wav(text, wav_file)
                elif cfg is not None:
                    # Older/newer streaming-only piper builds.
                    chunks = list(voice.synthesize(text, syn_config=cfg))
                    if not chunks:
                        return b""
                    import numpy as np

                    wav_file.setnchannels(1)
                    wav_file.setsampwidth(2)
                    wav_file.setframerate(int(chunks[0].sample_rate))
                    wav_file.writeframes(
                        b"".join(
                            np.asarray(c.audio_int16_array, dtype=np.int16).tobytes()
                            for c in chunks
                        )
                    )
                else:
                    voice.synthesize(text, wav_file)
            return buf.getvalue()

        return await asyncio.to_thread(_run)

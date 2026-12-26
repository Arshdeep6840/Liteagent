"""Clean protocol interfaces for LiteAgent's modular voice stack."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class WakeWordDetection:
    """Result from one processed PCM16 16kHz audio frame."""

    detected: bool
    score: float
    model_name: str
    phrase: str = "Hey Lite"


@dataclass(slots=True)
class VADState:
    """State emitted by a Voice Activity Detector on one PCM16 audio frame."""

    is_speech: bool
    rms: float
    speech_started: bool
    utterance_ended: bool


class WakeWordEngine(Protocol):
    """Acoustic wake-word detector processing local 16kHz mono PCM16 frames."""

    @property
    def available(self) -> bool: ...

    @property
    def engine_name(self) -> str: ...

    @property
    def model_loaded(self) -> bool: ...

    @property
    def model_path(self) -> str: ...

    @property
    def license_info(self) -> str: ...

    def load(self) -> bool: ...

    def process_frame(self, pcm16_bytes: bytes) -> WakeWordDetection: ...

    def reset(self) -> None: ...

    def unload(self) -> None: ...


class VADEngine(Protocol):
    """Voice activity detector determining speech start and silence timeout."""

    def process_frame(self, pcm16_bytes: bytes) -> VADState: ...

    def reset(self) -> None: ...


class STTEngine(Protocol):
    """Speech-to-text transcription engine."""

    @property
    def is_loaded(self) -> bool: ...

    async def transcribe(self, audio_bytes: bytes) -> str: ...

    def unload(self) -> None: ...


class TTSEngine(Protocol):
    """Text-to-speech synthesis engine."""

    @property
    def is_loaded(self) -> bool: ...

    async def synthesize(self, text: str) -> bytes: ...

    def unload(self) -> None: ...

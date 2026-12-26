"""Optional lazy-loaded local voice (STT, TTS, VAD, wake-word, orchestration) package."""

from liteagent.voice.orchestrator import VoiceCommandOrchestrator, strip_wake_phrase
from liteagent.voice.stt import LazyWhisperSTT
from liteagent.voice.tts import LazyPiperTTS
from liteagent.voice.vad import EnergyVAD, compute_pcm16_rms
from liteagent.voice.wakeword import OpenWakeWordEngine

__all__ = [
    "EnergyVAD",
    "LazyPiperTTS",
    "LazyWhisperSTT",
    "OpenWakeWordEngine",
    "VoiceCommandOrchestrator",
    "compute_pcm16_rms",
    "strip_wake_phrase",
]

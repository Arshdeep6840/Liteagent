"""Optional lazy-loaded local voice (STT + TTS) package."""

from liteagent.voice.stt import LazyWhisperSTT
from liteagent.voice.tts import LazyPiperTTS

__all__ = ["LazyPiperTTS", "LazyWhisperSTT"]

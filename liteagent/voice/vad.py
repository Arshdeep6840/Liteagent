"""Zero-dependency adaptive RMS Voice Activity Detector (16-bit PCM, 16 kHz mono)."""

from __future__ import annotations

import math
import struct

from liteagent.voice.interfaces import VADState


def compute_pcm16_rms(pcm16_bytes: bytes) -> float:
    """Compute normalized RMS amplitude (0.0..1.0) of little-endian 16-bit PCM."""
    count = len(pcm16_bytes) // 2
    if count <= 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", pcm16_bytes[: count * 2])
    sum_sq = 0.0
    for s in samples:
        norm = s / 32768.0
        sum_sq += norm * norm
    return math.sqrt(sum_sq / count)


class EnergyVAD:
    """Lightweight adaptive-noise-floor VAD with configurable silence timeout."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        silence_timeout_ms: int = 1500,
        min_speech_ms: int = 180,
        max_utterance_ms: int = 15000,
        base_threshold: float = 0.018,
    ) -> None:
        self.sample_rate = max(8000, sample_rate)
        self.silence_timeout_ms = max(400, min(silence_timeout_ms, 8000))
        self.min_speech_ms = max(60, min(min_speech_ms, 2000))
        self.max_utterance_ms = max(2000, min(max_utterance_ms, 60000))
        self.base_threshold = max(0.004, min(base_threshold, 0.4))
        self._noise_floor = 0.005
        self._in_speech = False
        self._speech_ms = 0.0
        self._silence_ms = 0.0
        self._utterance_ms = 0.0

    def reset(self) -> None:
        self._in_speech = False
        self._speech_ms = 0.0
        self._silence_ms = 0.0
        self._utterance_ms = 0.0

    @property
    def current_threshold(self) -> float:
        return max(self.base_threshold, self._noise_floor * 2.4)

    def process_frame(self, pcm16_bytes: bytes) -> VADState:
        """Analyze one PCM16 chunk and signal speech start / utterance end."""
        num_samples = len(pcm16_bytes) // 2
        if num_samples <= 0:
            return VADState(is_speech=False, rms=0.0, speech_started=False, utterance_ended=False)

        frame_ms = (num_samples / self.sample_rate) * 1000.0
        rms = compute_pcm16_rms(pcm16_bytes)
        threshold = self.current_threshold
        is_speech = rms >= threshold

        speech_started = False
        utterance_ended = False

        if not self._in_speech:
            if is_speech:
                self._speech_ms += frame_ms
                if self._speech_ms >= self.min_speech_ms:
                    self._in_speech = True
                    self._silence_ms = 0.0
                    self._utterance_ms = self._speech_ms
                    speech_started = True
            else:
                self._speech_ms = 0.0
                # Slowly track quiet ambient noise floor (capped so loud speech never poisons it).
                self._noise_floor = (0.95 * self._noise_floor) + (0.05 * min(rms, 0.04))
        else:
            self._utterance_ms += frame_ms
            if is_speech:
                self._silence_ms = 0.0
            else:
                self._silence_ms += frame_ms

            if self._silence_ms >= self.silence_timeout_ms or (
                self._utterance_ms >= self.max_utterance_ms
            ):
                utterance_ended = True
                self.reset()

        return VADState(
            is_speech=is_speech,
            rms=round(rms, 5),
            speech_started=speech_started,
            utterance_ended=utterance_ended,
        )

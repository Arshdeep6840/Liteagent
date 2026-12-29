"""Real local openWakeWord (ONNX) wake-word engine with strict honest availability."""

from __future__ import annotations

import gc
import importlib.util
import os
import time
from pathlib import Path
from typing import Any

from liteagent.voice.interfaces import WakeWordDetection

DEFAULT_WAKE_PHRASE = "Hey Lite"
_PACKAGE_MODELS_DIR = Path(__file__).resolve().parent / "models"
DEFAULT_MODEL_CANDIDATES = (
    _PACKAGE_MODELS_DIR / "hey_lite.onnx",
    Path("data/models/hey_lite.onnx"),
    Path("models/hey_lite.onnx"),
)


class OpenWakeWordEngine:
    """Lazy-loaded local openWakeWord ONNX detector (zero cloud audio streaming).

    Never fakes wake-word detection: if `openwakeword` / `onnxruntime` / `numpy`
    are not installed OR no wake-word `.onnx` model file exists, `available` /
    `model_loaded` honestly report `False`.
    """

    def __init__(
        self,
        *,
        model_path: str | None = None,
        phrase: str = DEFAULT_WAKE_PHRASE,
        threshold: float = 0.5,
        cooldown_seconds: float = 2.5,
    ) -> None:
        env_path = os.environ.get("LITEAGENT_WAKEWORD_MODEL_PATH", "").strip()
        self._configured_path = (model_path or env_path or "").strip()
        self.phrase = phrase.strip() or DEFAULT_WAKE_PHRASE
        self.threshold = max(0.1, min(threshold, 0.95))
        self.cooldown_seconds = max(0.5, min(cooldown_seconds, 10.0))
        self._model: Any = None
        self._model_name = ""
        self._last_trigger_ts = 0.0
        self._load_error = ""

    def _resolve_model_path(self) -> Path | None:
        if self._configured_path:
            p = Path(self._configured_path)
            return p if p.is_file() else None
        for cand in DEFAULT_MODEL_CANDIDATES:
            if cand.is_file():
                return cand
        return None

    @property
    def engine_name(self) -> str:
        return "openwakeword"

    @property
    def package_installed(self) -> bool:
        return (
            importlib.util.find_spec("openwakeword") is not None
            and importlib.util.find_spec("onnxruntime") is not None
            and importlib.util.find_spec("numpy") is not None
        )

    @property
    def pretrained_models(self) -> list[str]:
        """List any pretrained openWakeWord ONNX wake-word models installed locally."""
        spec = importlib.util.find_spec("openwakeword")
        if spec is None or not spec.origin:
            return []
        res_dir = Path(spec.origin).parent / "resources" / "models"
        if not res_dir.is_dir():
            return []
        infra = {"melspectrogram", "embedding_model", "silero_vad"}
        return sorted(p.stem for p in res_dir.glob("*.onnx") if p.stem not in infra)

    @property
    def model_path(self) -> str:
        resolved = self._resolve_model_path()
        return str(resolved) if resolved is not None else self._configured_path

    @property
    def model_exists(self) -> bool:
        return self._resolve_model_path() is not None

    @property
    def available(self) -> bool:
        return self.package_installed and self.model_exists

    @property
    def model_loaded(self) -> bool:
        return self._model is not None

    @property
    def load_error(self) -> str:
        """Honest last model-load error (empty when loaded or not attempted)."""
        return self._load_error

    @property
    def license_info(self) -> str:
        return (
            "openWakeWord engine: Apache 2.0 (free, offline ONNX). "
            "Custom hey_lite.onnx models are owned by their creator. "
            "Pretrained openWakeWord community models use CC BY-NC-SA 4.0."
        )

    def load(self) -> bool:
        """Load the real ONNX wake-word model lazily (never downloads silently)."""
        if self._model is not None:
            return True
        if not self.package_installed:
            return False
        resolved = self._resolve_model_path()
        if resolved is None:
            return False
        try:
            from openwakeword.model import Model  # type: ignore[import-not-found]

            kwargs: dict[str, Any] = {
                "wakeword_models": [str(resolved)],
                "enable_speex_noise_suppression": False,
                "inference_framework": "onnx",
            }
            # Prefer the bundled feature extractors so wake-word works fully
            # offline without downloading openWakeWord resources at runtime.
            mel = _PACKAGE_MODELS_DIR / "melspectrogram.onnx"
            emb = _PACKAGE_MODELS_DIR / "embedding_model.onnx"
            if mel.is_file():
                kwargs["melspec_model_path"] = str(mel)
            if emb.is_file():
                kwargs["embedding_model_path"] = str(emb)
            self._model = Model(**kwargs)
            self._model_name = resolved.stem
            self._load_error = ""
            return True
        except Exception as exc:  # honest failure, never fake detection
            self._model = None
            self._load_error = f"{type(exc).__name__}: {exc}"
            return False

    def process_frame(self, pcm16_bytes: bytes) -> WakeWordDetection:
        """Run acoustic wake-word inference on one 16kHz mono PCM16 chunk."""
        if not self.load() or self._model is None:
            return WakeWordDetection(
                detected=False,
                score=0.0,
                model_name="",
                phrase=self.phrase,
            )
        import numpy as np  # type: ignore[import-not-found]

        arr = np.frombuffer(pcm16_bytes, dtype=np.int16)
        if arr.size == 0:
            return WakeWordDetection(
                detected=False,
                score=0.0,
                model_name=self._model_name,
                phrase=self.phrase,
            )
        preds = self._model.predict(arr)
        best_name = self._model_name
        best_score = 0.0
        for name, score in (preds or {}).items():
            s = float(score)
            if s > best_score:
                best_score = s
                best_name = str(name)

        now = time.monotonic()
        triggered = False
        if best_score >= self.threshold and (now - self._last_trigger_ts) >= self.cooldown_seconds:
            self._last_trigger_ts = now
            triggered = True
            self.reset()

        return WakeWordDetection(
            detected=triggered,
            score=round(best_score, 4),
            model_name=best_name,
            phrase=self.phrase,
        )

    def reset(self) -> None:
        if self._model is not None and hasattr(self._model, "reset"):
            try:
                self._model.reset()
            except Exception:
                pass

    def unload(self) -> None:
        self._model = None
        gc.collect()

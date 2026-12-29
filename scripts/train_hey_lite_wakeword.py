"""Train a real openWakeWord-compatible `hey_lite.onnx` acoustic wake-word model.

This script produces a genuine local keyword-spotting model for the "Hey Lite"
wake phrase without any cloud service or access key:

1. Synthesizes positive ("Hey Lite") and negative speech clips locally using
   Piper TTS voices (multiple speakers, rates, and noise scales).
2. Extracts openWakeWord's official audio embeddings
   (`melspectrogram.onnx` + `embedding_model.onnx`).
3. Trains a compact MLP classifier and exports it to ONNX with openWakeWord's
   expected input `[1, 16, 96]` and output `[1, 1]` score contract.
4. Reports held-out validation false-positive/false-negative rates.

Optional tooling only (not needed to *run* LiteAgent with the shipped model):

    uv pip install openwakeword onnxruntime numpy scipy scikit-learn onnx piper-tts
    python -m piper.download_voices --download-dir <voices-dir> \
        en_US-amy-low en_US-lessac-medium en_US-ryan-medium en_GB-alan-low
    python scripts/train_hey_lite_wakeword.py \
        --voices-dir <voices-dir> \
        --output liteagent/voice/models/hey_lite.onnx
"""

from __future__ import annotations

import argparse
import json
import os
import random
import wave
from collections.abc import Iterable
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
EMBEDDING_FRAMES = 16
EMBEDDING_DIM = 96

POSITIVE_PHRASES = [
    "Hey Lite",
    "Hey Lite!",
    "Hey lite.",
    "Hey, Lite",
    "Hey Lite?",
]

NEGATIVE_PHRASES = [
    "Hey",
    "Hay",
    "They",
    "Light",
    "A light",
    "Delight",
    "Polite",
    "Lite",
    "Late",
    "Like",
    "Hey there",
    "Hey little",
    "Hey later",
    "Hey like",
    "Hey late",
    "Hey night",
    "Hey right",
    "Hey LiteAgent",
    "Hey let's go",
    "They light",
    "A light",
    "Alright",
    "Late",
    "Hey mate",
    "Hey Siri",
    "Hey Jarvis",
    "Okay Google",
    "Hello LiteAgent",
    "What's the weather today?",
    "Search for Python tutorials.",
    "Open Chrome.",
    "Check my system status.",
    "Find a file in my workspace.",
    "Explain machine learning.",
    "Send a WhatsApp message to Raman.",
    "List files in my workspace.",
    "Play music.",
    "Set a timer for five minutes.",
    "What time is it?",
    "Good morning.",
    "Thank you very much.",
    "Turn on the lights.",
    "Call mom.",
    "Open the browser and search for recipes.",
    "Tell me a joke.",
    "Stop listening.",
    "Start listening.",
    "How are you doing today?",
    "Could you please repeat that?",
]


def _num_speakers(voice_path: Path) -> int:
    meta = voice_path.with_suffix(voice_path.suffix + ".json")
    # Piper stores metadata as <voice>.onnx.json
    meta = Path(str(voice_path) + ".json")
    if not meta.is_file() or not hasattr(_num_speakers, "_cache"):
        if not hasattr(_num_speakers, "_cache"):
            _num_speakers._cache = {}  # type: ignore[attr-defined]
    cache: dict[str, int] = _num_speakers._cache  # type: ignore[attr-defined]
    key = str(voice_path)
    if key not in cache:
        try:
            raw = json.loads(meta.read_text(encoding="utf-8"))
            cache[key] = max(1, int(raw.get("num_speakers") or 1))
        except Exception:
            cache[key] = 1
    return cache[key]


def _pick_speaker(voice_path: Path, rng: random.Random) -> int | None:
    n = _num_speakers(voice_path)
    if n <= 1:
        return None
    return rng.randrange(0, n)


def _resample_to_16k(audio: np.ndarray, src_rate: int) -> np.ndarray:
    """Resample mono float audio to 16 kHz using polyphase filtering."""
    if src_rate == SAMPLE_RATE:
        return audio.astype(np.float32)
    from math import gcd

    from scipy.signal import resample_poly

    g = gcd(SAMPLE_RATE, src_rate)
    up = SAMPLE_RATE // g
    down = src_rate // g
    return resample_poly(audio, up, down).astype(np.float32)


def _to_int16(audio: np.ndarray) -> np.ndarray:
    clipped = np.clip(audio, -1.0, 1.0)
    return (clipped * 32767.0).astype(np.int16)


def _synth_voice(
    voice_path: Path,
    text: str,
    *,
    length_scale: float,
    noise_scale: float,
    noise_w_scale: float,
    rng: random.Random,
    speaker_id: int | None = None,
) -> tuple[np.ndarray, int]:
    """Synthesize one phrase with piper-tts and return (float mono, sample_rate)."""
    from piper.voice import PiperVoice  # type: ignore[import-not-found]
    from piper_tts.config import SynthesisConfig  # type: ignore[import-not-found]

    if not hasattr(_synth_voice, "_voice_cache"):
        _synth_voice._voice_cache = {}  # type: ignore[attr-defined]
    cache: dict[str, object] = _synth_voice._voice_cache  # type: ignore[attr-defined]
    key = str(voice_path)
    if key not in cache:
        cache[key] = PiperVoice.load(key)
    voice = cache[key]

    cfg = SynthesisConfig(
        length_scale=length_scale,
        noise_scale=noise_scale,
        noise_w_scale=noise_w_scale,
        normalize_audio=True,
        volume=1.0,
        sentence_silence=0.0,
        speaker_id=speaker_id,
    )
    chunks = list(voice.synthesize(text, syn_config=cfg))  # type: ignore[attr-defined]
    if not chunks:
        return np.zeros(0, dtype=np.float32), SAMPLE_RATE
    sr = int(chunks[0].sample_rate)
    audio = np.concatenate([np.asarray(c.audio_float_array, dtype=np.float32) for c in chunks])
    return audio, sr


def _add_noise_and_pad(
    audio: np.ndarray,
    *,
    rng: random.Random,
    prefix_s: float,
    suffix_s: float,
    snr_db: float | None,
) -> np.ndarray:
    sr = SAMPLE_RATE
    prefix = np.zeros(int(prefix_s * sr), dtype=np.float32)
    suffix = np.zeros(int(suffix_s * sr), dtype=np.float32)
    if snr_db is not None and len(audio) > 0:
        signal_power = float(np.mean(audio**2)) + 1e-9
        noise_power = signal_power / (10.0 ** (snr_db / 10.0))
        # Slight ambient low-level noise in prefix/suffix too.
        prefix += rng_numpy(rng, len(prefix)) * np.sqrt(noise_power) * 0.4
        suffix += rng_numpy(rng, len(suffix)) * np.sqrt(noise_power) * 0.4
        audio = audio + rng_numpy(rng, len(audio)) * np.sqrt(noise_power)
    elif rng.random() < 0.5:
        # Silent or very quiet background.
        quiet = 10 ** (-55.0 / 20.0)
        prefix += rng_numpy(rng, len(prefix)) * quiet
        suffix += rng_numpy(rng, len(suffix)) * quiet
    out = np.concatenate([prefix, audio, suffix]).astype(np.float32)
    gain = 10 ** (rng.uniform(-6.0, 3.0) / 20.0)
    return np.clip(out * gain, -1.0, 1.0)


def rng_numpy(rng: random.Random, length: int) -> np.ndarray:
    # Use a deterministic per-call numpy RNG seeded from the stdlib RNG.
    gen = np.random.default_rng(rng.getrandbits(32))
    return gen.standard_normal(length).astype(np.float32)


def _extract_streaming_windows(features, audio_i16: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Extract exact openWakeWord feature windows using its streaming path.

    Returns (windows shape (N, 1536), end_times_seconds shape (N,)).
    Frames before 1.6 s are skipped because openWakeWord's feature buffer is
    seeded with random embeddings until 16 real frames have accumulated.
    """
    features.reset()
    if len(audio_i16) < 2 * SAMPLE_RATE:
        audio_i16 = np.pad(audio_i16, (0, 2 * SAMPLE_RATE - len(audio_i16)))
    pad = (-len(audio_i16)) % 1280
    if pad:
        audio_i16 = np.pad(audio_i16, (0, pad))
    windows: list[np.ndarray] = []
    times: list[float] = []
    for start in range(0, len(audio_i16), 1280):
        chunk = audio_i16[start : start + 1280].astype(np.int16)
        features(chunk)
        end_s = (start + 1280) / SAMPLE_RATE
        if end_s < 1.6:
            continue
        feat = features.get_features(EMBEDDING_FRAMES)
        if getattr(feat, "shape", ()) != (1, EMBEDDING_FRAMES, EMBEDDING_DIM):
            continue
        windows.append(np.asarray(feat, dtype=np.float32).reshape(-1))
        times.append(end_s)
    if not windows:
        return (
            np.zeros((0, EMBEDDING_FRAMES * EMBEDDING_DIM), dtype=np.float32),
            np.zeros((0,), dtype=np.float32),
        )
    return np.asarray(windows, dtype=np.float32), np.asarray(times, dtype=np.float32)


def _positive_windows_for_phrase(
    features, audio_i16: np.ndarray, phrase_end_s: float
) -> np.ndarray:
    wins, times = _extract_streaming_windows(features, audio_i16)
    if wins.shape[0] == 0:
        return wins
    # Label the feature frame nearest the phrase end plus the following frame
    # (80 ms later), matching streaming inference cadence.
    nearest = int(np.argmin(np.abs(times - phrase_end_s)))
    idxs = sorted({nearest, min(nearest + 1, wins.shape[0] - 1)})
    return wins[idxs]


def _load_feature_extractor():
    from openwakeword.utils import AudioFeatures  # type: ignore[import-not-found]

    bundled_dir = Path(__file__).resolve().parents[1] / "liteagent" / "voice" / "models"
    kwargs: dict[str, object] = {"inference_framework": "onnx"}
    mel = bundled_dir / "melspectrogram.onnx"
    emb = bundled_dir / "embedding_model.onnx"
    if mel.is_file():
        kwargs["melspec_model_path"] = str(mel)
    if emb.is_file():
        kwargs["embedding_model_path"] = str(emb)
    return AudioFeatures(**kwargs)


def build_dataset(
    voices_dir: Path,
    *,
    seed: int = 1337,
    augment_positives: int = 200,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Generate embeddings/labels and return X_train, y_train, X_val, y_val."""
    rng = random.Random(seed)
    voice_paths = sorted(voices_dir.glob("*.onnx"))
    if not voice_paths:
        raise SystemExit(f"No Piper .onnx voices found in {voices_dir}")
    print(f"[train] Using {len(voice_paths)} Piper voices: {[p.stem for p in voice_paths]}")

    features = _load_feature_extractor()
    X_pos: list[np.ndarray] = []
    X_neg: list[np.ndarray] = []

    # Hold out two voices for validation to measure real speaker generalization.
    if len(voice_paths) > 3:
        train_voices = voice_paths[:-2]
        val_voices = voice_paths[-2:]
    elif len(voice_paths) > 1:
        train_voices = voice_paths[:-1]
        val_voices = voice_paths[-1:]
    else:
        train_voices = voice_paths
        val_voices = voice_paths

    rates = [0.82, 0.9, 0.97, 1.04, 1.12, 1.22, 1.32]

    def add_positives(voice_list: list[Path], target_x: list[np.ndarray], limit_per_voice: int) -> None:
        added_total = 0
        for vp in voice_list:
            added_this_voice = 0
            for phrase in POSITIVE_PHRASES:
                for rate in rates:
                    if added_this_voice >= limit_per_voice:
                        break
                    noise_scale = rng.uniform(0.3, 0.9)
                    noise_w = rng.uniform(0.5, 1.1)
                    try:
                        audio, sr = _synth_voice(
                            vp,
                            phrase,
                            length_scale=rate,
                            noise_scale=noise_scale,
                            noise_w_scale=noise_w,
                            rng=rng,
                            speaker_id=_pick_speaker(vp, rng),
                        )
                    except Exception as exc:
                        print(f"[train] synth failed ({vp.stem}, {phrase!r}): {exc}")
                        continue
                    if audio.size == 0:
                        continue
                    audio = _resample_to_16k(audio, sr)
                    for _ in range(2):
                        if added_this_voice >= limit_per_voice:
                            break
                        # openWakeWord's 16-embedding window ends ~2.0s into the
                        # stream, so provide enough pre-phrase context for the
                        # positive window to align with the phrase end.
                        phrase_dur = len(audio) / SAMPLE_RATE
                        prefix_s = max(1.55, 2.08 - phrase_dur) + rng.uniform(0.0, 0.45)
                        suffix_s = rng.uniform(0.3, 0.65)
                        snr = rng.choice([None, None, 20.0, 15.0, 10.0])
                        clip = _add_noise_and_pad(
                            audio,
                            rng=rng,
                            prefix_s=prefix_s,
                            suffix_s=suffix_s,
                            snr_db=snr,
                        )
                        phrase_end_s = prefix_s + len(audio) / SAMPLE_RATE
                        wins = _positive_windows_for_phrase(
                            features, _to_int16(clip), phrase_end_s
                        )
                        if wins.shape[0] == 0:
                            continue
                        target_x.append(wins)
                        added_this_voice += 1
                        added_total += 1
                if added_this_voice >= limit_per_voice:
                    break
        print(
            f"[train] Added {added_total} positive clips across {len(voice_list)} voices "
            f"({sum(x.shape[0] for x in target_x)} windows)"
        )

    def add_negatives(voice_list: list[Path], target_x: list[np.ndarray]) -> None:
        clips = 0
        for vp in voice_list:
            for phrase in NEGATIVE_PHRASES:
                rate = rng.choice([0.9, 1.0, 1.1])
                try:
                    audio, sr = _synth_voice(
                        vp,
                        phrase,
                        length_scale=rate,
                        noise_scale=rng.uniform(0.4, 0.8),
                        noise_w_scale=rng.uniform(0.6, 1.0),
                        rng=rng,
                        speaker_id=_pick_speaker(vp, rng),
                    )
                except Exception as exc:
                    print(f"[train] synth failed ({vp.stem}, {phrase!r}): {exc}")
                    continue
                audio = _resample_to_16k(audio, sr)
                clip = _add_noise_and_pad(
                    audio,
                    rng=rng,
                    prefix_s=rng.uniform(1.35, 2.0),
                    suffix_s=rng.uniform(0.35, 0.75),
                    snr_db=rng.choice([None, None, 20.0, 15.0]),
                )
                wins, _times = _extract_streaming_windows(features, _to_int16(clip))
                if wins.shape[0] == 0:
                    continue
                # Sample windows across the clip, always including trailing frames.
                idxs = list(range(wins.shape[0]))
                if len(idxs) > 18:
                    idxs = sorted(set(idxs[-12:] + rng.sample(idxs, 10)))
                target_x.append(wins[idxs])
                clips += 1
        # Pure silence/noise negatives.
        for _ in range(30):
            noise = rng_numpy(rng, SAMPLE_RATE * 3) * rng.uniform(0.0005, 0.05)
            wins, _times = _extract_streaming_windows(features, _to_int16(noise))
            if wins.shape[0] > 0:
                target_x.append(wins[-min(8, wins.shape[0]) :])
        print(f"[train] Added {clips} negative clips ({sum(x.shape[0] for x in target_x)} windows)")

    add_positives(train_voices, X_pos, augment_positives)
    add_negatives(train_voices, X_neg)

    X_val_pos: list[np.ndarray] = []
    X_val_neg: list[np.ndarray] = []
    if val_voices:
        add_positives(val_voices, X_val_pos, max(50, augment_positives))
        add_negatives(val_voices, X_val_neg)

    X_train = np.concatenate([np.concatenate(X_pos), np.concatenate(X_neg)], axis=0)
    y_train = np.concatenate(
        [
            np.ones(sum(x.shape[0] for x in X_pos), dtype=np.int64),
            np.zeros(sum(x.shape[0] for x in X_neg), dtype=np.int64),
        ]
    )
    if X_val_pos and X_val_neg:
        X_val = np.concatenate([np.concatenate(X_val_pos), np.concatenate(X_val_neg)], axis=0)
        y_val = np.concatenate(
            [
                np.ones(sum(x.shape[0] for x in X_val_pos), dtype=np.int64),
                np.zeros(sum(x.shape[0] for x in X_val_neg), dtype=np.int64),
            ]
        )
    else:
        X_val, y_val = X_train, y_train
    return X_train, y_train, X_val, y_val


def train_classifier(X_train: np.ndarray, y_train: np.ndarray, kind: str = "mlp"):
    if kind == "linear":
        from sklearn.linear_model import LogisticRegression  # type: ignore[import-not-found]

        clf = LogisticRegression(C=0.05, max_iter=2000, random_state=42)
        clf.fit(X_train, y_train)
        return clf
    from sklearn.neural_network import MLPClassifier  # type: ignore[import-not-found]

    clf = MLPClassifier(
        hidden_layer_sizes=(24,),
        activation="relu",
        solver="adam",
        alpha=1e-2,
        batch_size=64,
        learning_rate_init=1e-3,
        max_iter=300,
        early_stopping=True,
        validation_fraction=0.12,
        n_iter_no_change=25,
        random_state=42,
    )
    clf.fit(X_train, y_train)
    return clf


def export_onnx(clf, output_path: Path) -> None:
    """Export sklearn MLP to openWakeWord-compatible ONNX [1,16,96] -> [1,1]."""
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    if hasattr(clf, "coefs_"):
        coefs = [np.asarray(w, dtype=np.float32) for w in clf.coefs_]
        intercepts = [np.asarray(b, dtype=np.float32) for b in clf.intercepts_]
    else:
        # LogisticRegression stores weights as (1, n_features)
        coefs = [np.asarray(clf.coef_, dtype=np.float32).T]
        intercepts = [np.asarray(clf.intercept_, dtype=np.float32)]
    n_layers = len(coefs)
    if n_layers not in (1, 2):
        raise ValueError("Expected a 1- or 2-layer classifier")

    nodes = []
    initializers = []
    current = "input_flat"

    # Reshape [1,16,96] -> [1,1536]
    shape_const = numpy_helper.from_array(np.array([1, -1], dtype=np.int64), name="flat_shape")
    initializers.append(shape_const)
    nodes.append(helper.make_node("Reshape", ["input", "flat_shape"], ["input_flat"]))
    current = "input_flat"

    for i, (w, b) in enumerate(zip(coefs, intercepts, strict=True)):
        w_name = f"W{i}"
        b_name = f"B{i}"
        initializers.append(numpy_helper.from_array(w, name=w_name))
        initializers.append(numpy_helper.from_array(b.reshape(1, -1), name=b_name))
        gemm_out = f"gemm{i}"
        nodes.append(helper.make_node("Gemm", [current, w_name, b_name], [gemm_out]))
        current = gemm_out
        if i < n_layers - 1:
            act_out = f"relu{i}"
            nodes.append(helper.make_node("Relu", [current], [act_out]))
            current = act_out

    nodes.append(helper.make_node("Sigmoid", [current], ["raw_prob"]))
    # Match openWakeWord pred shape/access: prediction[0][0][0] -> return float score.
    # Output shape [1, 1] works with openWakeWord's predict(); reshape to [1,1,1] is
    # also accepted, but we keep [1,1] exactly like official models.
    graph = helper.make_graph(
        nodes,
        "hey_lite_wakeword",
        [helper.make_tensor_value_info("input", TensorProto.FLOAT, [1, EMBEDDING_FRAMES, EMBEDDING_DIM])],
        [helper.make_tensor_value_info("raw_prob", TensorProto.FLOAT, [1, 1])],
        initializer=initializers,
    )
    model = helper.make_model(
        graph,
        opset_imports=[helper.make_opsetid("", 13)],
        producer_name="liteagent-hey-lite-trainer",
    )
    model.ir_version = 8
    onnx.checker.check_model(model)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(model, str(output_path))
    print(f"[train] Exported ONNX model to {output_path} ({output_path.stat().st_size} bytes)")


def evaluate_onnx(model_path: Path, X_val: np.ndarray, y_val: np.ndarray) -> None:
    import onnxruntime as ort  # type: ignore[import-not-found]

    sess = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    inp = sess.get_inputs()[0].name
    scores = np.array(
        [float(sess.run(None, {inp: x.reshape(1, EMBEDDING_FRAMES, EMBEDDING_DIM).astype(np.float32)})[0].ravel()[0]) for x in X_val]
    )
    for thresh in (0.3, 0.5, 0.7):
        pred = scores >= thresh
        pos = y_val == 1
        neg = y_val == 0
        tpr = float(np.mean(pred[pos])) if pos.any() else 0.0
        fpr = float(np.mean(pred[neg])) if neg.any() else 0.0
        print(
            f"[eval] thr={thresh:.1f} val TPR={tpr:.3f} "
            f"FPR={fpr:.3f} (pos={int(pos.sum())}, neg={int(neg.sum())})"
        )
    print(f"[eval] score range: min={scores.min():.4f} max={scores.max():.4f} mean={scores.mean():.4f}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voices-dir", type=Path, required=True)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("liteagent/voice/models/hey_lite.onnx"),
    )
    parser.add_argument("--seed", type=int, default=1337)
    parser.add_argument("--positives", type=int, default=50)
    parser.add_argument("--save-dataset", type=Path, default=None)
    parser.add_argument("--load-dataset", type=Path, default=None)
    parser.add_argument("--classifier", choices=["mlp", "linear"], default="mlp")
    args = parser.parse_args()

    if args.load_dataset is not None and args.load_dataset.is_file():
        loaded = np.load(args.load_dataset)
        X_train, y_train, X_val, y_val = (
            loaded["X_train"],
            loaded["y_train"],
            loaded["X_val"],
            loaded["y_val"],
        )
    else:
        X_train, y_train, X_val, y_val = build_dataset(
            args.voices_dir,
            seed=args.seed,
            augment_positives=args.positives,
        )
        if args.save_dataset is not None:
            args.save_dataset.parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(
                args.save_dataset,
                X_train=X_train,
                y_train=y_train,
                X_val=X_val,
                y_val=y_val,
            )
    print(
        f"[train] Dataset: train={X_train.shape} pos={int(y_train.sum())} "
        f"neg={int((y_train == 0).sum())}; val={X_val.shape} "
        f"pos={int(y_val.sum())} neg={int((y_val == 0).sum())}"
    )
    clf = train_classifier(X_train, y_train, kind=args.classifier)
    loss = getattr(clf, "loss_", None)
    if loss is not None:
        print(f"[train] Residual training loss: {loss:.4f}, iterations: {clf.n_iter_}")
    export_onnx(clf, args.output)
    evaluate_onnx(args.output, X_val, y_val)


if __name__ == "__main__":
    main()
